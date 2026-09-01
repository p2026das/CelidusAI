# data_sources/freecad

**SOURCE A — My own FreeCAD models.**

Put `.FCStd` files (and optionally their `.FCStd1`/`.FCStd2` backups) here,
one part per file, named with the part name:

```
data_sources/freecad/
├── my_mounting_plate.FCStd
├── crank_shaft.FCStd
└── README.md
```

Ingestion:

```bash
python -m scripts.parsers.freecad_parser --dir data_sources/freecad --out data/raw/freecad_my.jsonl
```

What is extracted (see `schemas/cad_schema.json`):

- document/object names and types
- Body / PartDesign / Part feature hierarchy (in build order)
- sketches: geometry entities + constraints (type codes preserved)
- placements (position + rotation), expressions
- feature dependencies (`ObjectDeps`)
- primitive + feature parameters (pad/pocket/revolve/hole/fillet/chamfer/…)
- pattern / mirror / boolean operations

What is **not** extractable from the file and is marked `"unknown"`:

- bounding box, volume, surface area, center of mass (kernel-computed; only
  filled when the parser runs inside/next to FreeCAD headless)
- human constraint names (only type codes + values are stored)
- materials unless the file carries them
- engineering intent

Rules: never edit files in this folder from code; treat it as read-only
input. Keep source data separate from generated data.
