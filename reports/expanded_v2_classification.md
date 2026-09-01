# Expanded Dataset Classification (Phase G)

Every record ran through structural check -> generate() -> real headless FreeCAD execution.

| Split | A | B | C | D |
|---|---|---|---|---|
| train | 93 | 434 | 72 | 0 |
| validation | 23 | 20 | 6 | 0 |
| test | 18 | 3 | 8 | 0 |

| Class | Meaning |
|---|---|
| A | directly trainable: re-executed headlessly in FreeCAD, valid solid, measured geometry |
| B | trainable after transformation: supported op types but missing dims/sketch geometry (never invented) |
| C | CAD knowledge only: build123d or unsupported op types |
| D | invalid / unusable |

## Class B reasons (top)

- compile unsupported: 457

## Class C reasons (top)

- compile unsupported: 71
- execution failed: 12
- execution produced no valid solid: 3
