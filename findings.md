# Findings — Phase 10A

## Environment
- FreeCAD python: `D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe` (imports FreeCAD + Part fine).
- `src/validated_cad/executor.py` needs FreeCAD python (imports FreeCAD lazily).
- System python (cpython 3.11/3.14) used for non-FreeCAD scripts.

## Dataset
- expanded_v2: train=527, validation=33, test=28 (588 total).
- Record keys: part, parameters, operations (CAD IR), expected_geometry,
  instruction, cad_plan, freecad_code, source{kind}, difficulty, nl_source,
  feature_history, has_parameters, meta.
- source kinds: synthetic, freecad_fcstd, build123d, user_build.
- freecad_code is "unknown" for most freecad_fcstd-derived records.
- expected_geometry may contain "unknown" strings (esp. freecad_fcstd records).

## Generator capability (current)
- Primitives: create_box/cylinder/sphere/cone/torus
- Booleans: fuse/fuse_many/cut/common/common_many
- Sketches: sketch (recovery from record params), sketch_rectangle, sketch_circle,
  sketch_slot, sketch_polyline; sketch_line/sketch_arc blocked (open profiles)
- Features: add_pad, add_pocket, add_revolve, add_loft, add_sweep, add_hole,
  add_fillet, add_chamfer
- Patterns: add_linear_pattern, add_polar_pattern, mirror_object
- Blocked/unsupported: add_groove, add_multitransform, add_draft, add_thickness,
  add_text, sketch_spline, sketch_regular_polygon, add_prism, add_cylinder,
  degenerate booleans with <2 prior solids, missing sketch geometry.

## Key blocker (from existing reports)
- "sketch geometry missing (op: sketch)": ~212 records — generic `sketch` ops
  with no record-level sketches[].geometry and no recoverable params.
- add_revolve missing positive length: revolve ops that carry profile dims but
  the generator path needs profile first.
- degenerate booleans: cut ops with empty booleans and <2 prior solids.

## Validation infrastructure
- Tolerances: dimension 0.001mm, radius 0.001mm, position 0.01mm, angle 0.01deg,
  volume 0.1% rel (+abs floor), count exact.
- executor.detect_holes / detect_features: bore topology detection.
- GeometryValidator: requirements (from parameters + instruction text) vs measured;
  plus reproducibility pass vs recorded expected_geometry.
- Leakage checker: 8 duplicate categories, cross-split + benchmark checks.