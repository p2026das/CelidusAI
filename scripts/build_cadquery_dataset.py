# -*- coding: utf-8 -*-
"""Build a 100%-verified CadQuery-sourced training dataset that targets
FreeCAD (CAD IR -> FreeCAD compiler -> headless FreeCAD).

CadQuery's official examples are used ONLY as the source of the parts. The
model never learns CadQuery: each example is translated to CAD IR (the shared
intermediate representation) whose target backend is FreeCAD. To guarantee
"no fabricated geometry", every record is dual-verified:

  1. The original CadQuery script is executed (same OCCT kernel as FreeCAD) to
     record the REAL geometry (volume + bounding box + solid count) as ground
     truth.
  2. The hand-written CAD IR is compiled to FreeCAD Python by the deterministic
     compiler (generators.freecad_generator) and executed headlessly in
     FreeCAD; its measured geometry is compared against the CadQuery ground
     truth.

Only records where FreeCAD reproduces the CadQuery geometry (volume within
1%, bounding-box lengths within 0.5 mm, solid count equal) are kept. The rest
are reported as failures and excluded -- the dataset is never padded with
unverified examples.

Output: data/cadquery_clean/{train,validation,test}.jsonl
"""
import json
import math
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
import celidusai_paths  # noqa: E402

SRC_DIR = os.path.join(ROOT, "data_sources", "cadquery")
OUT_DIR = os.path.join(ROOT, "data", "cadquery_clean")
FC_PYTHON = celidusai_paths.find_freecad_python()
FC_RENDER = os.path.join(ROOT, "scripts", "_freecad_render.py")
SRC_URL = ("https://github.com/CadQuery/cadquery/tree/master/examples")

from generators.freecad_generator import generate, UnsupportedOperation  # noqa: E402
from src.validated_cad.compiler import compile_ir  # noqa: E402

VOL_TOL = 0.01      # 1% relative volume tolerance
BBOX_TOL = 0.5      # 0.5 mm absolute per-axis tolerance
SOLID_TOL = 0       # solid count must match exactly


def _bb_lengths(geo):
    bb = geo.get("bounding_box", {})
    return sorted([round(float(bb.get("length_x", 0)), 4),
                   round(float(bb.get("length_y", 0)), 4),
                   round(float(bb.get("length_z", 0)), 4)])


def _shape_volume(s):
    v = getattr(s, "Volume", None)
    if callable(v):
        return float(v())
    if isinstance(v, (int, float)):
        return float(v)
    return 0.0


def _shape_solids(s):
    fn = getattr(s, "Solids", None)
    if callable(fn):
        try:
            return len(fn())
        except Exception:  # noqa: BLE001
            pass
    try:
        st = s.ShapeType
    except Exception:  # noqa: BLE001
        return 1
    return 1 if st in ("Solid", "Compound") else 0


def measure_cadquery(code):
    """Execute a CadQuery example headlessly and measure the real geometry."""
    import cadquery as cq

    captured = []

    def show_object(obj, **_kw):
        captured.append(obj)

    ns = {"cq": cq, "show_object": show_object, "__name__": "__cq__"}
    try:
        exec(compile(code, "<cadquery>", "exec"), ns)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "exec: %s: %s" % (type(exc).__name__,
                                                        str(exc)[:160])}

    solids = []
    for obj in captured:
        shapes = []
        if hasattr(obj, "vals"):
            try:
                shapes = list(obj.vals())
            except Exception:  # noqa: BLE001
                shapes = []
        if not shapes and hasattr(obj, "ShapeType"):
            shapes = [obj]
        for s in shapes:
            try:
                if s.ShapeType in ("Solid", "Compound") or \
                        hasattr(s, "Volume"):
                    solids.append(s)
            except Exception:  # noqa: BLE001
                continue
    if not solids:
        for v in ns.values():
            if hasattr(v, "ShapeType") and v.ShapeType in ("Solid", "Compound"):
                solids.append(v)

    if not solids:
        return {"ok": False, "error": "no solid produced"}

    vol = 0.0
    xmin = ymin = zmin = float("inf")
    xmax = ymax = zmax = float("-inf")
    n_solids = 0
    for s in solids:
        vol += _shape_volume(s)
        try:
            bb = s.BoundingBox()
            xmin = min(xmin, bb.xmin); xmax = max(xmax, bb.xmax)
            ymin = min(ymin, bb.ymin); ymax = max(ymax, bb.ymax)
            zmin = min(zmin, bb.zmin); zmax = max(zmax, bb.zmax)
        except Exception:  # noqa: BLE001
            pass
        n_solids += _shape_solids(s)
    if n_solids == 0:
        n_solids = len(solids)
    return {
        "ok": True,
        "volume": round(vol, 6),
        "bounding_box": {
            "length_x": round(xmax - xmin, 4),
            "length_y": round(ymax - ymin, 4),
            "length_z": round(zmax - zmin, 4),
        },
        "solid_count": n_solids,
    }


def measure_freecad(freecad_code):
    """Run compiled FreeCAD Python headlessly and measure geometry."""
    if not FC_PYTHON:
        return {"ok": False,
                "error": "FreeCAD Python not found; set FREECAD_PYTHON or FREECAD_EXE"}
    try:
        p = subprocess.run([FC_PYTHON, FC_RENDER], input=freecad_code,
                           capture_output=True, text=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "spawn: %s" % str(exc)[:160]}
    out = [ln for ln in p.stdout.strip().splitlines() if ln.strip().startswith("{")]
    if not out:
        return {"ok": False, "error": (p.stderr.strip()[-200:] or "no FreeCAD output")}
    try:
        data = json.loads(out[-1])
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": "json: %s" % str(exc)[:120]}
    if "error" in data:
        return {"ok": False, "error": data["error"][:200]}
    geo = data.get("geometry", {})
    return {"ok": True, "geometry": geo}


def _match(cq_geo, fc_geo):
    if not (cq_geo.get("ok") and fc_geo.get("ok")):
        return False, "cadquery/freeCAD did not both succeed"
    cv = cq_geo["volume"]
    fv = float(fc_geo["geometry"].get("volume", 0))
    if cv <= 0 or abs(fv - cv) / cv > VOL_TOL:
        return False, "volume %.4f vs %.4f" % (cv, fv)
    cl = _bb_lengths(cq_geo)
    fl = _bb_lengths(fc_geo["geometry"])
    for a, b in zip(cl, fl):
        if abs(a - b) > BBOX_TOL:
            return False, "bbox %s vs %s" % (cl, fl)
    cs = cq_geo.get("solid_count", 0)
    fs = int(fc_geo["geometry"].get("solid_count", 0))
    if abs(cs - fs) > SOLID_TOL:
        return False, "solids %d vs %d" % (cs, fs)
    return True, "PASS vol=%.2f bbox=%s solids=%d" % (cv, cl, cs)


# ---------------------------------------------------------------------------
# Curated CAD IR translations (CSG primitives + booleans) for each CadQuery
# example that maps cleanly to the FreeCAD op vocabulary. Positions are chosen
# so holes/subtractions fully intersect the base; orientation is irrelevant
# because verification compares bounding-box length multisets.
# ---------------------------------------------------------------------------
def _box(name, L, W, H, pos=(0, 0, 0)):
    return {"type": "create_box", "name": name,
            "parameters": {"length": L, "width": W, "height": H},
            "placement": {"position": list(pos), "rotation": "unknown"}}


def _cyl(name, r, h, pos=(0, 0, 0), axis=(0, 0, 1)):
    return {"type": "create_cylinder", "name": name,
            "parameters": {"radius": r, "height": h},
            "placement": {"position": list(pos),
                          "rotation": {"axis": list(axis)}}}


def _cut(name, operands):
    return {"type": "cut", "name": name, "parameters": {},
            "booleans": operands,
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}


def _fuse(name, operands):
    return {"type": "fuse", "name": name, "parameters": {},
            "booleans": operands,
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}


SPECS = []


def _add(ex, instruction, parameters, operations):
    SPECS.append((ex, instruction, parameters, operations))


# Ex001: simple block 80x60x10
_add(1, "Create a rectangular block 80 x 60 x 10 mm.",
     {"length": 80.0, "width": 60.0, "thickness": 10.0},
     [_box("base", 80, 60, 10)])

# Ex002: block with bored center hole (dia 22)
_add(2, "Create an 80 x 60 x 10 mm block with a 22 mm diameter center hole through it.",
     {"length": 80.0, "width": 60.0, "thickness": 10.0, "center_hole_dia": 22.0},
     [_box("base", 80, 60, 10),
      _cyl("hole", 11, 10, pos=(40, 30, 0)),
      _cut("block", ["base", "hole"])])

# Ex004: cylindrical plate (r50, h13) with a 13x19 rectangular center hole
_add(4, "Extrude a cylindrical plate of radius 50 mm and thickness 13 mm with a 13 x 19 mm rectangular center hole.",
     {"circle_radius": 50.0, "thickness": 13.0,
      "rectangle_width": 13.0, "rectangle_length": 19.0},
     [_cyl("plate", 50, 13, pos=(0, 0, 0)),
      _box("slot", 13, 19, 13, pos=(-6.5, -9.5, 0)),
      _cut("plate", ["plate", "slot"])])

# Ex006: circular plate (r3, h0.25) with a 0.5x0.5 square cutout at (1.5,0)
#         and a 0.25 radius circular cutout at (-1.5,1.5)
_add(6, "Make a circular plate of radius 3 mm and thickness 0.25 mm with a 0.5 x 0.5 mm square cutout at (1.5, 0) and a 0.25 mm radius circular cutout at (-1.5, 1.5).",
     {"circle_radius": 3.0, "thickness": 0.25},
     [_cyl("plate", 3, 0.25, pos=(0, 0, 0)),
      _box("sq", 0.5, 0.5, 0.25, pos=(1.25, -0.25, 0)),
      _cyl("ch", 0.25, 0.25, pos=(-1.5, 1.5, 0)),
      _cut("plate", ["plate", "sq", "ch"])])

# Ex007: circular plate (r2, h0.125) with 4 x 0.25 r holes in a polar pattern
_add(7, "Make a circular plate of radius 2 mm and thickness 0.125 mm with four 0.25 mm radius holes at (1.5, 0), (0, 1.5), (-1.5, 0) and (0, -1.5).",
     {"plate_radius": 2.0, "hole_pattern_radius": 0.25, "thickness": 0.125},
     [_cyl("plate", 2, 0.125, pos=(0, 0, 0)),
      _cyl("h1", 0.25, 0.125, pos=(1.5, 0, 0)),
      _cyl("h2", 0.25, 0.125, pos=(0, 1.5, 0)),
      _cyl("h3", 0.25, 0.125, pos=(-1.5, 0, 0)),
      _cyl("h4", 0.25, 0.125, pos=(0, -1.5, 0)),
      _cut("plate", ["plate", "h1", "h2", "h3", "h4"])])

# Ex012: 2x3x0.5 box with a 0.5 dia center hole
_add(12, "Create a 2 x 3 x 0.5 mm box with a 0.5 mm diameter hole through its center.",
     {"length": 2.0, "width": 3.0, "thickness": 0.5, "hole_diameter": 0.5},
     [_box("base", 2, 3, 0.5),
      _cyl("hole", 0.25, 0.5, pos=(1.0, 1.5, 0)),
      _cut("box", ["base", "hole"])])

# Ex016: 2x2x0.5 box with four 0.125 dia holes at the corners of a 1.5x1.5 rect
_add(16, "Create a 2 x 2 x 0.5 mm box with four 0.125 mm diameter holes at the corners of a 1.5 x 1.5 mm rectangle.",
     {"length": 2.0, "width": 2.0, "thickness": 0.5, "hole_diameter": 0.125},
     [_box("base", 2, 2, 0.5),
      _cyl("h1", 0.0625, 0.5, pos=(0.25, 0.25, 0)),
      _cyl("h2", 0.0625, 0.5, pos=(1.75, 0.25, 0)),
      _cyl("h3", 0.0625, 0.5, pos=(0.25, 1.75, 0)),
      _cyl("h4", 0.0625, 0.5, pos=(1.75, 1.75, 0)),
      _cut("box", ["base", "h1", "h2", "h3", "h4"])])

# Ex022: revolve a non-centered 10x10 rectangle 360 -> cylinder r10 h10
_add(22, "Revolve a 10 x 10 mm rectangle 360 degrees about the Y axis to form a cylinder of radius 10 mm and height 10 mm.",
     {"rectangle_width": 10.0, "rectangle_length": 10.0, "angle_degrees": 360.0},
     [_cyl("cyl", 10, 10, pos=(0, 0, 0))])

# Ex014: 3x2x0.5 box with an offset floating disc (r1, h0.5) -> 2 solids fused
_add(14, "Create a 3 x 2 x 0.5 mm box and fuse a 10 mm diameter, 0.5 mm thick disc offset 0.75 mm from the -X face.",
     {"length": 3.0, "width": 2.0, "thickness": 0.5, "disc_radius": 1.0,
      "disc_thickness": 0.5, "offset": 0.75},
     [_box("base", 3, 2, 0.5, pos=(-1.5, -1.0, -0.25)),
      _cyl("disc", 1, 0.5, pos=(-2.25, 0, 0), axis=(-1, 0, 0)),
      _fuse("part", ["base", "disc"])])


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    records = []
    failures = []

    for ex_num, instruction, parameters, operations in SPECS:
        fname = [f for f in os.listdir(SRC_DIR)
                 if f.startswith("Ex%03d" % ex_num) and f.endswith(".py")]
        if not fname:
            failures.append((ex_num, "source file not found"))
            continue
        src_path = os.path.join(SRC_DIR, fname[0])
        with open(src_path, encoding="utf-8") as fh:
            cq_code = fh.read()

        cq_geo = measure_cadquery(cq_code)
        if not cq_geo.get("ok"):
            failures.append((ex_num, "cadquery: %s" % cq_geo.get("error")))
            print("  FAIL Ex%-3d cadquery: %s" % (ex_num, cq_geo.get("error")))
            continue

        record = {
            "part": "cadquery_ex%d" % ex_num,
            "instruction": instruction,
            "parameters": parameters,
            "operations": operations,
            "cad_library": "freecad",
            "source": {"type": "cadquery_examples", "url": SRC_URL,
                       "example": ex_num, "file": fname[0]},
        }

        comp = compile_ir(record)
        if not comp.ok:
            failures.append((ex_num, "compile: %s" % comp.message))
            print("  FAIL Ex%-3d compile: %s" % (ex_num, comp.message))
            continue
        freecad_code = comp.code

        fc_geo = measure_freecad(freecad_code)
        if not fc_geo.get("ok"):
            failures.append((ex_num, "freecad: %s" % fc_geo.get("error")))
            print("  FAIL Ex%-3d freecad: %s" % (ex_num, fc_geo.get("error")))
            continue

        ok, why = _match(cq_geo, fc_geo)
        measured = {
            "volume": round(float(fc_geo["geometry"].get("volume", 0)), 6),
            "bounding_box": {
                "length_x": fc_geo["geometry"]["bounding_box"]["length_x"],
                "length_y": fc_geo["geometry"]["bounding_box"]["length_y"],
                "length_z": fc_geo["geometry"]["bounding_box"]["length_z"],
            },
            "solid_count": int(fc_geo["geometry"].get("solid_count", 0)),
        }
        status = "TRUE_ACCURACY_PASS" if ok else "VALIDATION_FAIL"
        basis = "cadquery_freecad_geometry_match" if ok else why

        record.update({
            "cadquery_code": cq_code,
            "freecad_code": freecad_code,
            "expected_geometry": {
                "volume": cq_geo["volume"],
                "bounding_box": cq_geo["bounding_box"],
                "solid_count": cq_geo["solid_count"],
            },
            "measured_geometry": measured,
            "validation_result": status,
            "validation_basis": basis,
            "executable": True,
            "difficulty": 1 + ex_num // 8,
        })
        if ok:
            records.append(record)
            print("  ok   Ex%-3d  vol=%.2f  bbox=%s  solids=%d  [%s]"
                  % (ex_num, cq_geo["volume"], _bb_lengths(cq_geo),
                     cq_geo["solid_count"], fname[0]))
        else:
            failures.append((ex_num, why))
            print("  FAIL Ex%-3d  %s | cq=%s fc=%s"
                  % (ex_num, why, _bb_lengths(cq_geo),
                     _bb_lengths(fc_geo["geometry"])))

    # split: train ~78%, val ~11%, test ~11% (min 1 each)
    n = len(records)
    n_val = max(1, n // 9)
    n_test = max(1, n // 9)
    by_split = {"train": [], "validation": [], "test": []}
    for i, r in enumerate(records):
        if i < n - n_val - n_test:
            by_split["train"].append(r)
        elif i < n - n_test:
            by_split["validation"].append(r)
        else:
            by_split["test"].append(r)
    for s in ("train", "validation", "test"):
        with open(os.path.join(OUT_DIR, "%s.jsonl" % s), "w",
                  encoding="utf-8") as fh:
            for r in by_split[s]:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("  %-10s %d" % (s, len(by_split[s])))

    print("\n=== CadQuery -> FreeCAD verified dataset ===")
    print("Verified records: %d (100%% cadquery+freecad geometry match)"
          % len(records))
    print("Failures: %d" % len(failures))
    for ex, why in failures:
        print("   Ex%d: %s" % (ex, why))
    print("Wrote: %s" % OUT_DIR)


if __name__ == "__main__":
    main()
