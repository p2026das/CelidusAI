# Executable Coverage Inventory - expanded_v2 (Phase 10A)

Every one of the 588 expanded_v2 records classified at compile level (real FreeCAD execution happens in the execution phase).

| Class | Meaning |
|---|---|
| A | already executable (compiles with current generator) |
| B | IR exists, code missing, recoverable (params/creation-order inference) |
| C | partially representable (some ops blocked) |
| D | currently not representable |
| E | invalid / ambiguous |

## Totals

| Metric | Value |
|---|---|
| total | 588 |
| already executable (A) | 154 |
| missing code, recoverable (B) | 86 |
| partially representable (C) | 336 |
| not representable (D) | 12 |
| invalid / ambiguous (E) | 0 |
| current executable coverage | 26.19% |
| max recoverable coverage | 40.82% |

## Per split

| Split | A | B | C | D | E |
|---|---|---|---|---|---|
| train | 109 | 79 | 327 | 12 | 0 |
| validation | 25 | 0 | 8 | 0 | 0 |
| test | 20 | 7 | 1 | 0 | 0 |

## Class by source kind

| Class | source | count |
|---|---|---|
| A | build123d | 2 |
| A | freecad_fcstd | 38 |
| A | synthetic | 100 |
| A | user_build | 14 |
| B | freecad_fcstd | 79 |
| B | user_build | 7 |
| C | build123d | 14 |
| C | freecad_fcstd | 321 |
| C | user_build | 1 |
| D | build123d | 3 |
| D | freecad_fcstd | 9 |

## Top blocking reasons (C/D)

- `sketch geometry missing (op(s): sketch)`: 214
- `sketch geometry missing (op(s): sketch); degenerate boolean (fewer than 2 prior solids)`: 46
- `degenerate boolean (fewer than 2 prior solids)`: 14
- `sketch geometry missing (op(s): sketch); extendable op(s) with uncertain params: add_groove`: 13
- `sketch geometry missing (op(s): sketch); extendable op(s) with uncertain params: add_multitransform`: 11
- `non-numeric parameter radius=None`: 9
- `sketch geometry missing (op(s): sketch); extendable op(s) with uncertain params: add_draft`: 6
- `sketch geometry missing (op(s): sketch); add_hole missing depth (and not through)`: 5
- `sketch geometry missing (op(s): sketch); add_hole missing depth (and not through); add_hole missing depth (and not through); extendable op(s) with uncertain params: add_multitransform`: 3
- `sketch geometry missing (op(s): sketch); extendable op(s) with uncertain params: add_thickness`: 2
- `add_hole missing depth (and not through)`: 2
- `sketch geometry missing (op(s): sketch); add_hole missing depth (and not through); add_hole missing depth (and not through); add_hole missing depth (and not through); add_hole missing depth (and not through)`: 1
