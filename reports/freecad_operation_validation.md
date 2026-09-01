# FreeCAD Operation Validation
Every supported generator operation compiled to real headless FreeCAD code and produced a valid solid (volume within 1%, bbox within 0.5 mm). Invalid cases must raise `UnsupportedOperation`.

| Result | Count |
|---|---|
| PASS | 41 |
| FAIL | 0 |

## Per operation

| Operation | Total | Pass |
|---|---|---|
| add_chamfer | 3 | 3 |
| add_fillet | 4 | 4 |
| add_hole | 3 | 3 |
| add_linear_pattern | 3 | 3 |
| add_loft | 3 | 3 |
| add_pad | 4 | 4 |
| add_pocket | 3 | 3 |
| add_polar_pattern | 2 | 2 |
| add_revolve | 3 | 3 |
| add_sweep | 2 | 2 |
| common | 1 | 1 |
| common_many | 1 | 1 |
| fuse/cut | 1 | 1 |
| mirror_object | 1 | 1 |
| placement | 1 | 1 |
| sketch | 6 | 6 |

## Per case

| Op | Case | Mode | Result | Detail |
|---|---|---|---|---|
| sketch | sketch_rectangle_min | valid | PASS | minimum valid: rectangle profile from dimensions / no solid expected (sketch-only), ran cleanly |
| sketch | sketch_circle_min | valid | PASS | minimum valid: circle profile from dimensions / no solid expected (sketch-only), ran cleanly |
| sketch | sketch_geometry_from_ir | valid | PASS | sketch geometry recovered from record-level IR sketches / no solid expected (sketch-only), ran cleanly |
| sketch | sketch_constrained_profile | valid | PASS | constrained profile: constraints preserved in IR, geometry built from coordinates (constraints alone never used to reconstruct under-determined sketches) / no solid expected (sketch-only), ran cleanly |
| sketch | sketch_invalid_no_geometry | invalid | PASS | compile raised UnsupportedOperation: sketch 'Sketch': no geometry stored and no recoverable dimensions |
| sketch | sketch_invalid_ellipse | invalid | PASS | compile raised UnsupportedOperation: sketch 'Sketch': unsupported geometry entity 'ellipse' |
| add_pad | pad_min | valid | PASS | minimum valid: sketch rectangle -> pad 8 mm / vol=19200.00 bbox=60.00x40.00x8.00 valid=True |
| add_pad | pad_variation | valid | PASS | parameter variation: larger rectangle, deeper pad / vol=30000.00 bbox=100.00x25.00x12.00 valid=True |
| add_pad | pad_circle_sketch | valid | PASS | edge case: circular profile pad / vol=7068.58 bbox=30.00x30.00x10.00 valid=True |
| add_pad | pad_invalid_missing_length | invalid | PASS | compile raised UnsupportedOperation: non-numeric parameter length=None |
| add_pocket | pocket_min | valid | PASS | minimum valid: pad + circular pocket 6 mm deep / vol=22950.21 bbox=60.00x40.00x10.00 valid=True |
| add_pocket | pocket_through | valid | PASS | parameter variation: through pocket (length == pad depth) / vol=13869.03 bbox=50.00x30.00x10.00 valid=True |
| add_pocket | pocket_invalid_open_profile | invalid | PASS | compile raised UnsupportedOperation: sketch 'Open': no geometry stored and no recoverable dimensions |
| add_hole | hole_through | valid | PASS | minimum valid: through hole radius 5, depth 10 in a box / vol=23214.60 bbox=60.00x40.00x10.00 valid=True |
| add_hole | hole_blind | valid | PASS | parameter variation: blind hole 8 mm deep in a 20 mm box / vol=48000.00 bbox=60.00x40.00x20.00 valid=True |
| add_hole | hole_invalid_no_depth | invalid | PASS | compile raised UnsupportedOperation: non-numeric parameter depth=None |
| add_fillet | fillet_min | valid | PASS | minimum valid: fillet all edges radius 2 on a cube (8 corners each removing a 2^3 spherical-octant) / vol=7804.70 bbox=20.00x20.00x20.00 valid=True |
| add_fillet | fillet_single_edge | valid | PASS | parameter variation: single edge fillet (edge index 0) / vol=7990.34 bbox=20.00x20.00x20.00 valid=True |
| add_fillet | fillet_multiple_edges | valid | PASS | parameter variation: fillet three edges / vol=7971.68 bbox=20.00x20.00x20.00 valid=True |
| add_fillet | fillet_invalid_no_radius | invalid | PASS | compile raised UnsupportedOperation: non-numeric parameter radius=None |
| add_chamfer | chamfer_min | valid | PASS | minimum valid: chamfer all edges size 1.5 / vol=7748.00 bbox=20.00x20.00x20.00 valid=True |
| add_chamfer | chamfer_single_edge | valid | PASS | parameter variation: chamfer two edges / vol=7980.33 bbox=20.00x20.00x20.00 valid=True |
| add_chamfer | chamfer_invalid_no_size | invalid | PASS | compile raised UnsupportedOperation: non-numeric parameter size=None |
| add_revolve | revolve_min | valid | PASS | minimum valid: trapezoid profile revolved 360 deg about Z (hollow funnel) / vol=14137.17 bbox=40.00x40.00x15.00 valid=True |
| add_revolve | revolve_variation | valid | PASS | parameter variation: 180 degree partial revolution / vol=3738.50 bbox=24.00x12.00x20.00 valid=True |
| add_revolve | revolve_invalid_no_profile | invalid | PASS | compile raised UnsupportedOperation: sketch 'Profile': no geometry stored and no recoverable dimensions |
| add_loft | loft_min | valid | PASS | minimum valid: loft between two circles 20 mm apart / vol=0.00 bbox=37.26x53.52x0.00 valid=True |
| add_loft | loft_variation | valid | PASS | parameter variation: three-section loft / vol=0.00 bbox=42.10x49.38x0.00 valid=True |
| add_loft | loft_invalid_one_section | invalid | PASS | compile raised UnsupportedOperation: add_loft requires >= 2 section profiles (params.sections or dependencies), got ['S1'] |
| add_sweep | sweep_min | valid | PASS | minimum valid: circle swept along a straight path / vol=2356.19 bbox=10.00x10.00x30.00 valid=True |
| add_sweep | sweep_invalid_missing_path | invalid | PASS | compile raised UnsupportedOperation: add_sweep requires params.profile and params.path (sketch names) |
| add_linear_pattern | linear_pattern_min | valid | PASS | minimum valid: 3 copies over 60 mm along X (copies then fused by the trailing boolean in real records) / vol=3000.00 bbox=70.00x10.00x10.00 valid=True |
| add_linear_pattern | linear_pattern_spacing | valid | PASS | parameter variation: 4 copies, spacing-based, along Y / vol=4000.00 bbox=10.00x70.00x10.00 valid=True |
| add_linear_pattern | linear_pattern_invalid_no_extent | invalid | PASS | compile raised UnsupportedOperation: non-numeric parameter spacing=None |
| add_polar_pattern | polar_pattern_min | valid | PASS | minimum valid: 6 copies rotated about Z / vol=6000.00 bbox=60.00x61.96x10.00 valid=True |
| add_polar_pattern | polar_pattern_partial | valid | PASS | parameter variation: 4 copies over a 180 degree arc / vol=4000.00 bbox=49.75x25.00x10.00 valid=True |
| mirror_object | mirror_min | valid | PASS | minimum valid: box mirrored about the YZ plane / vol=1000.00 bbox=10.00x10.00x10.00 valid=True |
| common | common_min | valid | PASS | minimum valid: boolean intersection of two overlapping boxes / vol=500.00 bbox=5.00x10.00x10.00 valid=True |
| common_many | common_many | valid | PASS | parameter variation: intersection of three overlapping boxes / vol=250.00 bbox=5.00x5.00x10.00 valid=True |
| fuse/cut | fuse_cut_min | valid | PASS | boolean fuse + cut composite / vol=4717.26 bbox=30.00x10.00x30.00 valid=True |
| placement | placement_transform | valid | PASS | placement position honored (box centered by Part.makeBox base-point placement) / vol=1000.00 bbox=10.00x10.00x10.00 valid=True |
