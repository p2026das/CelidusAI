# Benchmark_v2 Report (Phase C)

- Candidates generated: 186
- Executed headless FreeCAD, valid solid + measured geometry: 185
- Dropped as leaks vs expanded train: 0
- **Kept: 185**
- Per type: param=60, composition=66, operation=59 (minimum 50 each)
- Shortfalls: none

## Execution failures

- `benchmark_c_pad_fillet_003`: exec error: class StdFail_NotDone BRep_API: command not done

## Leak-dropped

None.

## Example (first of each type)

### param

- part: `benchmark_a_mounting_plate_000`
- instruction: Create an oversized mounting plate {length} mm long, {width} mm wide and {thickness} mm thick with four {hole_diameter} mm bolt holes, one at each corner.
- ops: ['create_box', 'create_cylinder', 'create_cylinder', 'create_cylinder', 'create_cylinder', 'cut']
- volume: 1473510.55 mm^3, bbox 286.0 x 237.0 x 22.0 mm

### composition

- part: `benchmark_b_plate_2hole_000`
- instruction: Create a rectangular plate {length} x {width} x {thickness} mm with two {hole_radius} mm radius holes, one on each side of the center line.
- ops: ['create_box', 'create_cylinder', 'create_cylinder', 'cut']
- volume: 41600.89 mm^3, bbox 133.0 x 85.0 x 4.0 mm

### operation

- part: `benchmark_c_pad_hole_000`
- instruction: Sketch a {length} x {width} mm rectangle and pad it {thickness} mm, hole.
- ops: ['sketch_rectangle', 'add_pad', 'sketch_circle', 'add_hole']
- volume: 110210.55 mm^3, bbox 104.0 x 82.0 x 13.0 mm

