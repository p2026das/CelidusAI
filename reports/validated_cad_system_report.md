# Validated CAD System Report

Pipeline: user prompt -> LLM IR -> IR validator -> deterministic compiler -> real FreeCAD execution -> geometry validator -> engineering constraints -> PASS/FAIL (repair loop until PASS or max attempts).

**MODEL ACCURACY** is first-attempt IR correctness. **SYSTEM VALIDATED CAD SUCCESS RATE** is the final PASS through generation -> validation -> repair -> re-validation. 100% is only claimed where every example actually passed the complete chain. No QLoRA training was started; fault_injection simulates an imperfect model to exercise repair.

Benchmark: `D:\celidus\data\benchmark_v2\test.jsonl`

## Per-configuration results

| Config | N | Model first-attempt rate | System validated rate | avg repair | max repair |
|---|---|---|---|---|---|
| deterministic_gold | 185 | 92.4% (171) | 92.4% (171) | 1.00 | 1 |
| fault_injection | 185 | 34.6% (64) | 68.1% (126) | 1.02 | 2 |

## Stage pass rates

| Config | IR valid | compiler | FreeCAD exec | geometry (first) |
|---|---|---|---|---|
| deterministic_gold | 100.0% | 100.0% | 100.0% | 93.0% |
| fault_injection | 75.1% | 75.1% | 74.6% | 34.6% |

## Failure categories (final failing examples)

### deterministic_gold

- volume_mismatch: 13
- count_mismatch: 9
- : 2
- hole_diameter_mismatch: 2
- zero_wall_thickness: 1
- pattern_out_of_bounds: 1
### fault_injection

- volume_mismatch: 68
- dimension_mismatch: 57
- radius_mismatch: 20
- count_mismatch: 16
- hole_diameter_mismatch: 7
- wall_volume_mismatch: 6
- invalid_shape: 1
- : 1
- zero_wall_thickness: 1
- pattern_out_of_bounds: 1

## Requirement verification

- deterministic_gold: 297 unverified requirement(s) reported (never silently passed)
- fault_injection: 237 unverified requirement(s) reported (never silently passed)

## Known benchmark data quirks (honest failures, not pipeline bugs)

- `benchmark_c_loft_*`: the generator's loft between coplanar circles produces a flat zero-volume shape; the `positive_volume` engineering constraint correctly fails.
- `benchmark_c_linear_holes_*`: the pattern's first hole sits on the plate edge and is half-cut, so `occurrences` cannot match the intended count; `expected_geometry` is consistent with the measured (clipped) solid.

## Repair recovery (fault_injection only)

- 126 of 162 non-unsupported fault runs recovered to PASS (77.8%). `unsupported_op` is injected to be unrepairable and always ends as an honest VALIDATION_FAILED.

## Detailed per-record results

| part | test | config | fault | first | final | repair | errors |
|---|---|---|---|---|---|---|---|
| `benchmark_a_mounting_plate_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_000` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_001` | param | fault_injection | dimension | no | PASS | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_a_mounting_plate_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_002` | param | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_003` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_a_mounting_plate_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_004` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_mounting_plate_005` | param | fault_injection | dimension | no | PASS | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_a_flange_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_flange_000` | param | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_a_flange_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_flange_001` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_flange_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_flange_002` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_flange_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_flange_003` | param | fault_injection | dimension | no | PASS | 1 | count_mismatch,dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_flange_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_flange_004` | param | fault_injection | radius | no | PASS | 1 | count_mismatch,dimension_mismatch,hole_diameter_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_flange_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_flange_005` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_a_shaft_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_000` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_shaft_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_001` | param | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_shaft_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_002` | param | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_a_shaft_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_003` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_shaft_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_004` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_shaft_005` | param | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_pipe_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_pipe_000` | param | fault_injection | radius | no | VALIDATION_FAILED | 0 | invalid_shape |
| `benchmark_a_pipe_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_pipe_001` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_a_pipe_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_pipe_002` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_pipe_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_pipe_003` | param | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_pipe_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_pipe_004` | param | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_a_pipe_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_pipe_005` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_hollow_box_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_000` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_001` | param | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch,wall_volume_mismatch |
| `benchmark_a_hollow_box_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_002` | param | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_003` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_a_hollow_box_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_004` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_hollow_box_005` | param | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch,wall_volume_mismatch |
| `benchmark_a_dumbbell_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_000` | param | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_001` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_dumbbell_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_002` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_003` | param | fault_injection | dimension | no | PASS | 1 | radius_mismatch,volume_mismatch |
| `benchmark_a_dumbbell_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_004` | param | fault_injection | radius | no | PASS | 1 | radius_mismatch,volume_mismatch |
| `benchmark_a_dumbbell_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_dumbbell_005` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_a_table_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_table_000` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_table_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_table_001` | param | fault_injection | dimension | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_a_table_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_table_002` | param | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_a_table_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_table_003` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_table_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_table_004` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_table_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_table_005` | param | fault_injection | dimension | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_a_bracket_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_bracket_000` | param | fault_injection | radius | no | PASS | 1 | hole_diameter_mismatch |
| `benchmark_a_bracket_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_bracket_001` | param | fault_injection | missing_param | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_bracket_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_bracket_002` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_bracket_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_bracket_003` | param | fault_injection | dimension | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_a_bracket_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_bracket_004` | param | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | count_mismatch,dimension_mismatch,hole_diameter_mismatch,volume_mismatch |
| `benchmark_a_bracket_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_bracket_005` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_cone_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_cone_000` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_cone_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_cone_001` | param | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_cone_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_cone_002` | param | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_a_cone_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_cone_003` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_a_cone_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_cone_004` | param | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_a_cone_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_cone_005` | param | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_washer_000` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_washer_000` | param | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_a_washer_001` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_washer_001` | param | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_a_washer_002` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_washer_002` | param | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_a_washer_003` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_washer_003` | param | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_washer_004` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_washer_004` | param | fault_injection | radius | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_a_washer_005` | param | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_a_washer_005` | param | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_b_plate_2hole_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_000` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_001` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_plate_2hole_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_002` | composition | fault_injection | swap_dims | no | PASS | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_b_plate_2hole_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_003` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_plate_2hole_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_004` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_2hole_005` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_ell_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ell_000` | composition | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_b_ell_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ell_001` | composition | fault_injection | missing_param | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_ell_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ell_002` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_ell_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ell_003` | composition | fault_injection | dimension | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_b_ell_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ell_004` | composition | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_ell_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ell_005` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_ring_pedestal_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_000` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_001` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_b_ring_pedestal_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_002` | composition | fault_injection | radius | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_b_ring_pedestal_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_003` | composition | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_b_ring_pedestal_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_004` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_ring_pedestal_005` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_b_window_frame_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_000` | composition | fault_injection | swap_dims | no | PASS | 1 | dimension_mismatch,volume_mismatch,wall_volume_mismatch |
| `benchmark_b_window_frame_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_001` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_window_frame_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_002` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_003` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch,wall_volume_mismatch |
| `benchmark_b_window_frame_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_004` | composition | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_b_window_frame_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_window_frame_005` | composition | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_b_stool_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_stool_000` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_stool_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_stool_001` | composition | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_stool_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_stool_002` | composition | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_b_stool_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_stool_003` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_stool_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_stool_004` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_stool_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_stool_005` | composition | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_cross_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cross_000` | composition | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_b_cross_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cross_001` | composition | fault_injection | missing_param | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_cross_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cross_002` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_cross_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cross_003` | composition | fault_injection | dimension | yes | PASS | 0 | - |
| `benchmark_b_cross_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cross_004` | composition | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_cross_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cross_005` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_tiered_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_000` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_001` | composition | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_tiered_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_002` | composition | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_b_tiered_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_003` | composition | fault_injection | missing_param | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_tiered_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_004` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_tiered_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_tiered_005` | composition | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_box_cone_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_000` | composition | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | dimension_mismatch |
| `benchmark_b_box_cone_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_001` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_box_cone_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_002` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_003` | composition | fault_injection | dimension | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_b_box_cone_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_004` | composition | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_b_box_cone_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_cone_005` | composition | fault_injection | missing_param | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_cylinder_slot_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_000` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_001` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_b_cylinder_slot_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_002` | composition | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_003` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_cylinder_slot_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_004` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_cylinder_slot_005` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_b_plate_center_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_center_000` | composition | fault_injection | radius | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_b_plate_center_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_center_001` | composition | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_b_plate_center_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_center_002` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_plate_center_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_center_003` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_b_plate_center_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_center_004` | composition | fault_injection | swap_dims | no | PASS | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_b_plate_center_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_plate_center_005` | composition | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_b_box_shell_000` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_000` | composition | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_001` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_001` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch,wall_volume_mismatch |
| `benchmark_b_box_shell_002` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_002` | composition | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_b_box_shell_003` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_003` | composition | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_b_box_shell_004` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_004` | composition | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_b_box_shell_005` | composition | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_b_box_shell_005` | composition | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch,wall_volume_mismatch |
| `benchmark_c_pad_hole_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_000` | operation | fault_injection | swap_dims | no | PASS | 1 | dimension_mismatch |
| `benchmark_c_pad_hole_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_001` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_pad_hole_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_002` | operation | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_003` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_pad_pocket_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_pocket_000` | operation | fault_injection | radius | no | PASS | 1 | radius_mismatch |
| `benchmark_c_pad_pocket_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_pocket_001` | operation | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_c_pad_pocket_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_pocket_002` | operation | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_c_pad_pocket_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_pocket_003` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_pad_fillet_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_fillet_000` | operation | fault_injection | swap_dims | no | PASS | 1 | dimension_mismatch |
| `benchmark_c_pad_fillet_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_fillet_001` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_pad_fillet_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_fillet_002` | operation | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_c_pad_chamfer_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_chamfer_000` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_pad_chamfer_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_chamfer_001` | operation | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_c_pad_chamfer_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_chamfer_002` | operation | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_c_pad_chamfer_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_chamfer_003` | operation | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_pocket_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_pocket_000` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_pad_hole_pocket_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_pocket_001` | operation | fault_injection | swap_dims | no | PASS | 1 | dimension_mismatch |
| `benchmark_c_pad_hole_pocket_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_pocket_002` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_pad_hole_pocket_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_pad_hole_pocket_003` | operation | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_c_pad_pattern_000` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_000` | operation | fault_injection | dimension | no | VALIDATION_FAILED | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_001` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_001` | operation | fault_injection | radius | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_002` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_002` | operation | fault_injection | missing_param | no | VALIDATION_FAILED | 2 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_003` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_003` | operation | fault_injection | occurrences | no | VALIDATION_FAILED | 2 | count_mismatch,volume_mismatch |
| `benchmark_c_revolve_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_revolve_000` | operation | fault_injection | dimension | yes | PASS | 0 | - |
| `benchmark_c_revolve_180_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_revolve_180_000` | operation | fault_injection | swap_dims | yes | PASS | 0 | - |
| `benchmark_c_loft_000` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_loft_000` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_sweep_000` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | ,volume_mismatch,zero_wall_thickness |
| `benchmark_c_sweep_000` | operation | fault_injection | none | no | VALIDATION_FAILED | 1 | ,volume_mismatch,zero_wall_thickness |
| `benchmark_c_polar_holes_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_polar_holes_000` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_c_polar_holes_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_polar_holes_001` | operation | fault_injection | radius | no | PASS | 1 | dimension_mismatch,radius_mismatch,volume_mismatch |
| `benchmark_c_polar_holes_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_polar_holes_002` | operation | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_c_polar_holes_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_polar_holes_003` | operation | fault_injection | occurrences | no | PASS | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_c_linear_holes_000` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_c_linear_holes_000` | operation | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_linear_holes_001` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,pattern_out_of_bounds,volume_mismatch |
| `benchmark_c_linear_holes_001` | operation | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | count_mismatch,dimension_mismatch,hole_diameter_mismatch,pattern_out_of_bounds,volume_mismatch |
| `benchmark_c_linear_holes_002` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_c_linear_holes_002` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_linear_holes_003` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_c_linear_holes_003` | operation | fault_injection | none | no | VALIDATION_FAILED | 1 | volume_mismatch |
| `benchmark_c_mirror_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_mirror_000` | operation | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_mirror_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_mirror_001` | operation | fault_injection | radius | yes | PASS | 0 | - |
| `benchmark_c_mirror_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_mirror_002` | operation | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_c_mirror_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_mirror_003` | operation | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_c_common_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_common_000` | operation | fault_injection | dimension | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_common_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_common_001` | operation | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_common_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_common_002` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_common_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_common_003` | operation | fault_injection | none | yes | PASS | 0 | - |
| `benchmark_c_hole_through_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_hole_through_000` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_hole_through_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_hole_through_001` | operation | fault_injection | radius | no | PASS | 1 | hole_diameter_mismatch,volume_mismatch |
| `benchmark_c_hole_through_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_hole_through_002` | operation | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_c_hole_through_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_hole_through_003` | operation | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_c_pad_pattern_hole_000` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,hole_diameter_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_hole_000` | operation | fault_injection | dimension | no | VALIDATION_FAILED | 1 | count_mismatch,dimension_mismatch,hole_diameter_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_hole_001` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_hole_001` | operation | fault_injection | swap_dims | no | VALIDATION_FAILED | 1 | count_mismatch,dimension_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_hole_002` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_hole_002` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_pad_pattern_hole_003` | operation | deterministic_gold | none | no | VALIDATION_FAILED | 1 | count_mismatch,hole_diameter_mismatch,volume_mismatch |
| `benchmark_c_pad_pattern_hole_003` | operation | fault_injection | none | no | VALIDATION_FAILED | 1 | count_mismatch,hole_diameter_mismatch,volume_mismatch |
| `benchmark_c_fillet_box_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_fillet_box_000` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_fillet_box_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_fillet_box_001` | operation | fault_injection | radius | no | PASS | 1 | radius_mismatch,volume_mismatch |
| `benchmark_c_fillet_box_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_fillet_box_002` | operation | fault_injection | missing_param | no | PASS | 1 | - |
| `benchmark_c_fillet_box_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_fillet_box_003` | operation | fault_injection | occurrences | yes | PASS | 0 | - |
| `benchmark_c_chamfer_box_000` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_chamfer_box_000` | operation | fault_injection | dimension | no | PASS | 1 | dimension_mismatch,volume_mismatch |
| `benchmark_c_chamfer_box_001` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_chamfer_box_001` | operation | fault_injection | swap_dims | no | PASS | 1 | dimension_mismatch |
| `benchmark_c_chamfer_box_002` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_chamfer_box_002` | operation | fault_injection | unsupported_op | no | VALIDATION_FAILED | 1 | - |
| `benchmark_c_chamfer_box_003` | operation | deterministic_gold | none | yes | PASS | 0 | - |
| `benchmark_c_chamfer_box_003` | operation | fault_injection | none | yes | PASS | 0 | - |
