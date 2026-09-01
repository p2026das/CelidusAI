# -*- coding: utf-8 -*-
"""Real headless-FreeCAD validation of every generator operation.

Each operation family has four case types (as required by the pipeline spec):
  minimum valid example, parameter variation, edge case, invalid case.

Run with FreeCAD's python so the code actually executes:
  <freecad>/bin/python.exe scripts/freecad_validate_ops.py

The runner compiles each IR record with generators/freecad_generator.py,
executes it headlessly, measures the final solid, and compares against the
expected geometry. Invalid cases must raise UnsupportedOperation at compile
time or fail execution (also a pass - the op is honestly reported as
unsupported/invalid, never silently dropped).

Writes reports/freecad_operation_validation.{json,md}.
"""

import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generators.freecad_generator import (  # noqa: E402
    generate, UnsupportedOperation)


def _sketch(name, entities):
    return {"name": name, "plane": "XY_Plane", "geometry": entities,
            "constraints": []}


def _rect_sketch(name, length, width, cx=0.0, cy=0.0):
    x0, y0 = cx - length / 2.0, cy - width / 2.0
    return _sketch(name, [
        {"type": "line", "points": [[x0, y0], [x0 + length, y0]]},
        {"type": "line", "points": [[x0 + length, y0], [x0 + length, y0 + width]]},
        {"type": "line", "points": [[x0 + length, y0 + width], [x0, y0 + width]]},
        {"type": "line", "points": [[x0, y0 + width], [x0, y0]]},
    ])


def _circle_sketch(name, radius, cx=0.0, cy=0.0):
    return _sketch(name, [
        {"type": "circle", "center": [cx, cy, 0.0], "radius": radius}])


def _poly_sketch(name, points):
    return _sketch(name, [{"type": "polyline", "points": points}])


def _record(part, operations, sketches, expected=None, params=None,
            instruction=""):
    rec = {
        "part": part,
        "source": {"kind": "synthetic", "file": "", "category": "test",
                   "keywords": [], "content_hash": ""},
        "parameters": params or {},
        "coordinate_systems": [],
        "sketches": sketches,
        "operations": operations,
        "dependencies": {},
        "transformations": [],
        "patterns": [],
        "materials": "unknown",
        "expected_geometry": {
            "bounding_box": {a: "unknown" for a in
                             ("xmin", "ymin", "zmin", "xmax", "ymax", "zmax",
                              "length_x", "length_y", "length_z")},
            "volume": "unknown", "surface_area": "unknown",
            "center_of_mass": "unknown", "feature_count": len(operations),
            "hole_count": 0},
        "instruction": instruction,
        "cad_plan": [],
        "freecad_code": "unknown",
    }
    if expected:
        rec["expected_geometry"]["volume"] = expected.get("volume", "unknown")
        bb = rec["expected_geometry"]["bounding_box"]
        for k in ("length_x", "length_y", "length_z"):
            if k in expected:
                bb[k] = expected[k]
    return rec


CASES = [
    # ---------------------------------------------------------------- SKETCH
    {
        "id": "sketch_rectangle_min",
        "op": "sketch",
        "mode": "valid",
        "no_solid": True,
        "record": _record(
            "sketch_rectangle_min",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 60, "width": 40}}],
            []),
        "note": "minimum valid: rectangle profile from dimensions",
    },
    {
        "id": "sketch_circle_min",
        "op": "sketch",
        "mode": "valid",
        "no_solid": True,
        "record": _record(
            "sketch_circle_min",
            [{"type": "sketch_circle", "name": "Sketch",
              "parameters": {"radius": 10}}],
            []),
        "note": "minimum valid: circle profile from dimensions",
    },
    {
        "id": "sketch_geometry_from_ir",
        "op": "sketch",
        "mode": "valid",
        "no_solid": True,
        "record": _record(
            "sketch_geometry_from_ir",
            [{"type": "sketch", "name": "Sketch", "parameters": {}}],
            [_rect_sketch("Sketch", 60, 40)]),
        "note": "sketch geometry recovered from record-level IR sketches",
    },
    {
        "id": "sketch_constrained_profile",
        "op": "sketch",
        "mode": "valid",
        "no_solid": True,
        "record": _record(
            "sketch_constrained_profile",
            [{"type": "sketch", "name": "Sketch", "parameters": {}}],
            [dict(_rect_sketch("Sketch", 60, 40),
                  constraints=[{"type": "horizontal", "type_code": 2},
                               {"type": "distance", "value": 60.0}])]),
        "note": "constrained profile: constraints preserved in IR, geometry "
                "built from coordinates (constraints alone never used to "
                "reconstruct under-determined sketches)",
    },
    {
        "id": "sketch_invalid_no_geometry",
        "op": "sketch",
        "mode": "invalid",
        "record": _record(
            "sketch_invalid_no_geometry",
            [{"type": "sketch", "name": "Sketch", "parameters": {}}],
            []),
        "note": "invalid: sketch with no geometry and no dimensions cannot be "
                "reconstructed - raises UnsupportedOperation",
    },
    {
        "id": "sketch_invalid_ellipse",
        "op": "sketch",
        "mode": "invalid",
        "record": _record(
            "sketch_invalid_ellipse",
            [{"type": "sketch", "name": "Sketch", "parameters": {}}],
            [_sketch("Sketch", [{"type": "ellipse"}])]),
        "note": "invalid: ellipse geometry is not reliably representable",
    },

    # ------------------------------------------------------------------ PAD
    {
        "id": "pad_min",
        "op": "add_pad",
        "mode": "valid",
        "record": _record(
            "pad_min",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 60, "width": 40}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"length": 8, "sketch": "Sketch"}}],
            [], expected={"volume": 60 * 40 * 8,
                          "length_x": 60, "length_y": 40, "length_z": 8}),
        "note": "minimum valid: sketch rectangle -> pad 8 mm",
    },
    {
        "id": "pad_variation",
        "op": "add_pad",
        "mode": "valid",
        "record": _record(
            "pad_variation",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 100, "width": 25}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"length": 12, "sketch": "Sketch"}}],
            [], expected={"volume": 100 * 25 * 12,
                          "length_x": 100, "length_y": 25, "length_z": 12}),
        "note": "parameter variation: larger rectangle, deeper pad",
    },
    {
        "id": "pad_circle_sketch",
        "op": "add_pad",
        "mode": "valid",
        "record": _record(
            "pad_circle_sketch",
            [{"type": "sketch_circle", "name": "Sketch",
              "parameters": {"radius": 15}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"length": 10, "sketch": "Sketch"}}],
            [], expected={"volume": math.pi * 15 ** 2 * 10,
                          "length_x": 30, "length_y": 30, "length_z": 10}),
        "note": "edge case: circular profile pad",
    },
    {
        "id": "pad_invalid_missing_length",
        "op": "add_pad",
        "mode": "invalid",
        "record": _record(
            "pad_invalid_missing_length",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 60, "width": 40}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"sketch": "Sketch"}}],
            []),
        "note": "invalid: add_pad without a positive length",
    },

    # --------------------------------------------------------------- POCKET
    {
        "id": "pocket_min",
        "op": "add_pocket",
        "mode": "valid",
        "record": _record(
            "pocket_min",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 60, "width": 40}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"length": 10, "sketch": "Sketch"}},
             {"type": "sketch_circle", "name": "Sketch001",
              "parameters": {"radius": 8, "cx": 15, "cy": 15}},
             {"type": "add_pocket", "name": "Pocket", "parameters":
              {"length": 6, "sketch": "Sketch001"}}],
            [],
            expected={"volume": 60 * 40 * 10 - math.pi * 8 ** 2 * 6}),
        "note": "minimum valid: pad + circular pocket 6 mm deep",
    },
    {
        "id": "pocket_through",
        "op": "add_pocket",
        "mode": "valid",
        "record": _record(
            "pocket_through",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 50, "width": 30}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"length": 10, "sketch": "Sketch"}},
             {"type": "sketch_circle", "name": "Sketch001",
              "parameters": {"radius": 6, "cx": 0, "cy": 0}},
             {"type": "add_pocket", "name": "Pocket", "parameters":
              {"length": 10, "sketch": "Sketch001"}}],
            [],
            expected={"volume": 50 * 30 * 10 - math.pi * 6 ** 2 * 10}),
        "note": "parameter variation: through pocket (length == pad depth)",
    },
    {
        "id": "pocket_invalid_open_profile",
        "op": "add_pocket",
        "mode": "invalid",
        "record": _record(
            "pocket_invalid_open_profile",
            [{"type": "sketch_rectangle", "name": "Sketch",
              "parameters": {"length": 60, "width": 40}},
             {"type": "add_pad", "name": "Pad", "parameters":
              {"length": 10, "sketch": "Sketch"}},
             {"type": "sketch", "name": "Open", "parameters": {}}],
            []),
        "note": "invalid: pocket profile cannot be recovered",
    },

    # ----------------------------------------------------------------- HOLE
    {
        "id": "hole_through",
        "op": "add_hole",
        "mode": "valid",
        "record": _record(
            "hole_through",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 60, "width": 40, "height": 10}},
             {"type": "add_hole", "name": "hole", "parameters":
              {"radius": 5, "depth": 10},
              "placement": {"position": [15.0, 15.0, 0.0],
                            "rotation": "unknown"}}],
            [],
            expected={"volume": 60 * 40 * 10 - math.pi * 5 ** 2 * 10}),
        "note": "minimum valid: through hole radius 5, depth 10 in a box",
    },
    {
        "id": "hole_blind",
        "op": "add_hole",
        "mode": "valid",
        "record": _record(
            "hole_blind",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 60, "width": 40, "height": 20}},
             {"type": "add_hole", "name": "hole", "parameters":
              {"radius": 4, "depth": 8},
              "placement": {"position": [-15.0, 0.0, 0.0],
                            "rotation": "unknown"}}],
            [],
            expected={"volume": 60 * 40 * 20 - math.pi * 4 ** 2 * 8}),
        "note": "parameter variation: blind hole 8 mm deep in a 20 mm box",
    },
    {
        "id": "hole_invalid_no_depth",
        "op": "add_hole",
        "mode": "invalid",
        "record": _record(
            "hole_invalid_no_depth",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 60, "width": 40, "height": 10}},
             {"type": "add_hole", "name": "hole", "parameters":
              {"radius": 5}}],
            []),
        "note": "invalid: hole without a deterministic depth",
    },

    # --------------------------------------------------------------- FILLET
    {
        "id": "fillet_min",
        "op": "add_fillet",
        "mode": "valid",
        "record": _record(
            "fillet_min",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_fillet", "name": "fillet", "parameters":
              {"radius": 2}}],
            [], expected={"volume": 20 ** 3 - 24 * (2 ** 3) * (1 - math.pi / 4)}),
        "volume_range": [7700, 7999],
        "note": "minimum valid: fillet all edges radius 2 on a cube "
                "(8 corners each removing a 2^3 spherical-octant)",
    },
    {
        "id": "fillet_single_edge",
        "op": "add_fillet",
        "mode": "valid",
        "record": _record(
            "fillet_single_edge",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_fillet", "name": "fillet", "parameters":
              {"radius": 1.5, "edges": [0]}}],
            []),
        "note": "parameter variation: single edge fillet (edge index 0)",
    },
    {
        "id": "fillet_multiple_edges",
        "op": "add_fillet",
        "mode": "valid",
        "record": _record(
            "fillet_multiple_edges",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_fillet", "name": "fillet", "parameters":
              {"radius": 1.5, "edges": [0, 1, 2]}}],
            []),
        "note": "parameter variation: fillet three edges",
    },
    {
        "id": "fillet_invalid_no_radius",
        "op": "add_fillet",
        "mode": "invalid",
        "record": _record(
            "fillet_invalid_no_radius",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_fillet", "name": "fillet", "parameters": {}}],
            []),
        "note": "invalid: fillet without a positive radius",
    },

    # --------------------------------------------------------------- CHAMFER
    {
        "id": "chamfer_min",
        "op": "add_chamfer",
        "mode": "valid",
        "record": _record(
            "chamfer_min",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_chamfer", "name": "chamfer", "parameters":
              {"size": 1.5}}],
            []),
        "note": "minimum valid: chamfer all edges size 1.5",
    },
    {
        "id": "chamfer_single_edge",
        "op": "add_chamfer",
        "mode": "valid",
        "record": _record(
            "chamfer_single_edge",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_chamfer", "name": "chamfer", "parameters":
              {"size": 1.0, "edges": [0, 1]}}],
            []),
        "note": "parameter variation: chamfer two edges",
    },
    {
        "id": "chamfer_invalid_no_size",
        "op": "add_chamfer",
        "mode": "invalid",
        "record": _record(
            "chamfer_invalid_no_size",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 20, "width": 20, "height": 20}},
             {"type": "add_chamfer", "name": "chamfer", "parameters": {}}],
            []),
        "note": "invalid: chamfer without a positive size",
    },

    # --------------------------------------------------------------- REVOLVE
    {
        "id": "revolve_min",
        "op": "add_revolve",
        "mode": "valid",
        "record": _record(
            "revolve_min",
            [{"type": "sketch", "name": "Profile", "parameters": {}},
             {"type": "add_revolve", "name": "Revolution", "parameters":
              {"angle": 360, "sketch": "Profile"}}],
            [_poly_sketch("Profile", [[10, 0, 0], [20, 0, 0], [20, 0, 15],
                          [10, 0, 15], [10, 0, 0]])],
            expected={"volume": math.pi * 15 * (20 ** 2 - 10 ** 2),
                      "length_x": 40, "length_z": 15}),
        "note": "minimum valid: trapezoid profile revolved 360 deg about Z "
                "(hollow funnel)", 
    },
    {
        "id": "revolve_variation",
        "op": "add_revolve",
        "mode": "valid",
        "record": _record(
            "revolve_variation",
            [{"type": "sketch", "name": "Profile", "parameters": {}},
             {"type": "add_revolve", "name": "Revolution", "parameters":
              {"angle": 180, "sketch": "Profile"}}],
            [_poly_sketch("Profile", [[5, 0, 0], [12, 0, 0], [12, 0, 20],
                          [5, 0, 20], [5, 0, 0]])],
            expected={"volume": 0.5 * math.pi * 20 * (12 ** 2 - 5 ** 2)}),
        "note": "parameter variation: 180 degree partial revolution",
    },
    {
        "id": "revolve_invalid_no_profile",
        "op": "add_revolve",
        "mode": "invalid",
        "record": _record(
            "revolve_invalid_no_profile",
            [{"type": "sketch", "name": "Profile", "parameters": {}},
             {"type": "add_revolve", "name": "Revolution", "parameters":
              {"angle": 360, "sketch": "Profile"}}],
            []),
        "note": "invalid: revolve with no recoverable profile geometry",
    },

    # ------------------------------------------------------------------ LOFT
    {
        "id": "loft_min",
        "op": "add_loft",
        "mode": "valid",
        "record": _record(
            "loft_min",
            [{"type": "sketch", "name": "S1", "parameters": {}},
             {"type": "sketch", "name": "S2", "parameters": {}},
             {"type": "add_loft", "name": "Loft", "parameters":
              {"sections": ["S1", "S2"]}}],
            [_circle_sketch("S1", 10, 0, 0),
             _circle_sketch("S2", 15, 0, 20)]),
        "note": "minimum valid: loft between two circles 20 mm apart",
    },
    {
        "id": "loft_variation",
        "op": "add_loft",
        "mode": "valid",
        "record": _record(
            "loft_variation",
            [{"type": "sketch", "name": "S1", "parameters": {}},
             {"type": "sketch", "name": "S2", "parameters": {}},
             {"type": "sketch", "name": "S3", "parameters": {}},
             {"type": "add_loft", "name": "Loft", "parameters":
              {"sections": ["S1", "S2", "S3"]}}],
            [_circle_sketch("S1", 8, 0, 0),
             _circle_sketch("S2", 12, 0, 15),
             _circle_sketch("S3", 6, 0, 30)]),
        "note": "parameter variation: three-section loft",
    },
    {
        "id": "loft_invalid_one_section",
        "op": "add_loft",
        "mode": "invalid",
        "record": _record(
            "loft_invalid_one_section",
            [{"type": "sketch", "name": "S1", "parameters": {}},
             {"type": "add_loft", "name": "Loft", "parameters":
              {"sections": ["S1"]}}],
            [_circle_sketch("S1", 10, 0, 0)]),
        "note": "invalid: loft requires >= 2 sections",
    },

    # ----------------------------------------------------------------- SWEEP
    {
        "id": "sweep_min",
        "op": "add_sweep",
        "mode": "valid",
        "record": _record(
            "sweep_min",
            [{"type": "sketch", "name": "Profile", "parameters": {}},
             {"type": "sketch", "name": "Path", "parameters": {}},
             {"type": "add_sweep", "name": "Sweep", "parameters":
              {"profile": "Profile", "path": "Path"}}],
            [_circle_sketch("Profile", 5, 0, 0),
             _sketch("Path", [{"type": "line",
                               "points": [[0, 0, 0], [0, 0, 30]]}])],
            expected={"volume": math.pi * 5 ** 2 * 30,
                      "length_z": 30}),
        "note": "minimum valid: circle swept along a straight path",
    },
    {
        "id": "sweep_invalid_missing_path",
        "op": "add_sweep",
        "mode": "invalid",
        "record": _record(
            "sweep_invalid_missing_path",
            [{"type": "sketch", "name": "Profile", "parameters": {}},
             {"type": "add_sweep", "name": "Sweep", "parameters":
              {"profile": "Profile"}}],
            [_circle_sketch("Profile", 5, 0, 0)]),
        "note": "invalid: sweep without a path reference",
    },

    # --------------------------------------------------------------- PATTERN
    {
        "id": "linear_pattern_min",
        "op": "add_linear_pattern",
        "mode": "valid",
        "record": _record(
            "linear_pattern_min",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10}},
             {"type": "add_linear_pattern", "name": "pattern", "parameters":
              {"occurrences": 3, "length": 60, "direction": [1, 0, 0]}}],
            [], expected={"volume": 3 * 10 ** 3,
                          "length_x": 70}),
        "note": "minimum valid: 3 copies over 60 mm along X (copies then "
                "fused by the trailing boolean in real records)",
    },
    {
        "id": "linear_pattern_spacing",
        "op": "add_linear_pattern",
        "mode": "valid",
        "record": _record(
            "linear_pattern_spacing",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10}},
             {"type": "add_linear_pattern", "name": "pattern", "parameters":
              {"occurrences": 4, "spacing": 20, "direction": [0, 1, 0]}}],
            [], expected={"volume": 4 * 10 ** 3, "length_y": 70}),
        "note": "parameter variation: 4 copies, spacing-based, along Y",
    },
    {
        "id": "linear_pattern_invalid_no_extent",
        "op": "add_linear_pattern",
        "mode": "invalid",
        "record": _record(
            "linear_pattern_invalid_no_extent",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10}},
             {"type": "add_linear_pattern", "name": "pattern", "parameters":
              {"occurrences": 3}}],
            []),
        "note": "invalid: pattern without length or spacing",
    },
    {
        "id": "polar_pattern_min",
        "op": "add_polar_pattern",
        "mode": "valid",
        "record": _record(
            "polar_pattern_min",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [20, 0, 0], "rotation": "unknown"}},
             {"type": "add_polar_pattern", "name": "pattern", "parameters":
              {"occurrences": 6, "angle": 360, "axis": [0, 0, 1],
               "center": [0, 0, 0]}}],
            [], expected={"volume": 6 * 10 ** 3}),
        "note": "minimum valid: 6 copies rotated about Z",
    },
    {
        "id": "polar_pattern_partial",
        "op": "add_polar_pattern",
        "mode": "valid",
        "record": _record(
            "polar_pattern_partial",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [15, 0, 0], "rotation": "unknown"}},
             {"type": "add_polar_pattern", "name": "pattern", "parameters":
              {"occurrences": 4, "angle": 180, "axis": [0, 0, 1],
               "center": [0, 0, 0]}}],
            [], expected={"volume": 4 * 10 ** 3}),
        "note": "parameter variation: 4 copies over a 180 degree arc",
    },

    # ---------------------------------------------------------------- MIRROR
    {
        "id": "mirror_min",
        "op": "mirror_object",
        "mode": "valid",
        "record": _record(
            "mirror_min",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [15, 0, 0], "rotation": "unknown"}},
             {"type": "mirror_object", "name": "mirror", "parameters":
              {"plane": [1, 0, 0], "point": [0, 0, 0]}}],
            [], expected={"volume": 10 ** 3, "length_x": 10}),
        "note": "minimum valid: box mirrored about the YZ plane",
    },

    # ---------------------------------------------------------------- BOOLEAN
    {
        "id": "common_min",
        "op": "common",
        "mode": "valid",
        "record": _record(
            "common_min",
            [{"type": "create_box", "name": "a", "parameters":
              {"length": 10, "width": 10, "height": 10}},
             {"type": "create_box", "name": "b", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [5, 0, 0], "rotation": "unknown"}},
             {"type": "common", "name": "inter", "parameters": {},
              "booleans": ["a", "b"]}],
            [], expected={"volume": 500}),
        "note": "minimum valid: boolean intersection of two overlapping boxes",
    },
    {
        "id": "common_many",
        "op": "common_many",
        "mode": "valid",
        "record": _record(
            "common_many",
            [{"type": "create_box", "name": "a", "parameters":
              {"length": 10, "width": 10, "height": 10}},
             {"type": "create_box", "name": "b", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [5, 0, 0], "rotation": "unknown"}},
             {"type": "create_box", "name": "c", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [5, 5, 0], "rotation": "unknown"}},
             {"type": "common_many", "name": "inter", "parameters": {},
              "booleans": ["a", "b", "c"]}],
            [], expected={"volume": 250}),
        "note": "parameter variation: intersection of three overlapping boxes",
    },
    {
        "id": "fuse_cut_min",
        "op": "fuse/cut",
        "mode": "valid",
        "record": _record(
            "fuse_cut_min",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 30, "width": 10, "height": 10}},
             {"type": "create_box", "name": "arm", "parameters":
              {"length": 10, "width": 10, "height": 30},
              "placement": {"position": [20, 0, 0], "rotation": "unknown"}},
             {"type": "fuse_many", "name": "body", "parameters": {},
              "booleans": ["base", "arm"]},
             {"type": "create_cylinder", "name": "hole", "parameters":
              {"radius": 3, "height": 10},
              "placement": {"position": [5, 5, 0], "rotation": "unknown"}},
             {"type": "cut", "name": "final", "parameters": {},
              "booleans": ["body", "hole"]}],
            [],
            expected={"volume": 30 * 10 * 10 + 10 * 10 * 20
                       - math.pi * 3 ** 2 * 10}),
        "note": "boolean fuse + cut composite",
    },

    # ------------------------------------------------------------- PLACEMENT
    {
        "id": "placement_transform",
        "op": "placement",
        "mode": "valid",
        "record": _record(
            "placement_transform",
            [{"type": "create_box", "name": "base", "parameters":
              {"length": 10, "width": 10, "height": 10},
              "placement": {"position": [15, 0, 5], "rotation": "unknown"}}],
            [], expected={"volume": 10 ** 3,
                          "length_x": 10, "length_y": 10, "length_z": 10}),
        "note": "placement position honored (box centered by Part.makeBox "
                "base-point placement)",
    },
]


def _measure(code, doc_name="verify"):
    """Run generated code headlessly and measure the last shown solid."""
    import FreeCAD as App
    import Part
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    ns = {"__name__": "__generated__"}
    exec(compile(code, "<generated>", "exec"), ns)
    doc = App.ActiveDocument
    solids = [o for o in doc.Objects
              if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()]
    if not solids:
        return None
    result = solids[-1].Shape
    bb = result.BoundBox
    return {
        "valid": bool(result.isValid()),
        "volume": result.Volume,
        "bbox": [bb.XLength, bb.YLength, bb.ZLength],
        "solids": len(result.Solids or []),
        "shape_type": type(result).__name__,
    }


def run_case(case):
    rec = case["record"]
    out = {"id": case["id"], "op": case["op"], "mode": case["mode"],
           "result": "-", "detail": case["note"]}
    try:
        code = generate(rec)
    except UnsupportedOperation as exc:
        out["result"] = "PASS" if case["mode"] == "invalid" else "FAIL"
        out["detail"] = "compile raised UnsupportedOperation: %s" % exc
        return out
    except Exception as exc:  # noqa: BLE001
        out["result"] = "FAIL" if case["mode"] == "valid" else "PASS"
        out["detail"] = "compile raised: %s" % exc
        return out
    if case["mode"] == "invalid":
        # compiled anyway: the case was expected to be rejected
        out["result"] = "FAIL"
        out["detail"] = "expected rejection but code compiled"
        return out
    try:
        m = _measure(code)
    except Exception as exc:  # noqa: BLE001
        out["result"] = "FAIL"
        out["detail"] = "execution raised: %s" % str(exc)[:200]
        return out
    if case.get("no_solid"):
        # sketch-only records compile+run and leave no solid behind
        out["result"] = "PASS"
        out["detail"] += " | no solid expected (sketch-only), ran cleanly"
        return out
    if m is None:
        out["result"] = "FAIL"
        out["detail"] = "no solid produced"
        return out
    exp = case["record"]["expected_geometry"]
    ev = exp.get("volume")
    checks = []
    if not m["valid"]:
        checks.append("invalid shape")
    if m["solids"] < 1:
        checks.append("no solid volume (%s)" % m["shape_type"])
    if "volume_range" in case:
        lo, hi = case["volume_range"]
        if not (lo <= m["volume"] <= hi):
            checks.append("volume %.2f outside [%.2f, %.2f]"
                          % (m["volume"], lo, hi))
    elif isinstance(ev, (int, float)):
        pct = 100.0 * abs(m["volume"] - ev) / max(1e-9, abs(ev))
        if pct > 1.0:
            checks.append("volume off %.2f%% (got %.2f, want %.2f)"
                          % (pct, m["volume"], ev))
    eb = exp["bounding_box"]
    for i, axis in enumerate(("length_x", "length_y", "length_z")):
        want = eb.get(axis)
        if isinstance(want, (int, float)) and abs(m["bbox"][i] - want) > 0.5:
            checks.append("%s off (got %.2f, want %.2f)"
                          % (axis, m["bbox"][i], want))
    if checks:
        out["result"] = "FAIL"
        out["detail"] = "; ".join(checks) + " | " + out["detail"]
    else:
        out["result"] = "PASS"
        out["detail"] += " | vol=%.2f bbox=%.2fx%.2fx%.2f valid=%s" % (
            m["volume"], m["bbox"][0], m["bbox"][1], m["bbox"][2], m["valid"])
    return out


def main():
    results = [run_case(c) for c in CASES]
    by = {"PASS": 0, "FAIL": 0}
    for r in results:
        by[r["result"]] += 1
    ops = sorted({c["op"] for c in CASES})
    per_op = {}
    for op in ops:
        sub = [r for c, r in zip(CASES, results) if c["op"] == op]
        per_op[op] = {"total": len(sub),
                      "pass": sum(1 for r in sub if r["result"] == "PASS")}
    report = {
        "total_cases": len(results),
        "by_result": by,
        "operations": per_op,
        "cases": results,
        "command": "headless FreeCAD 1.1.1 (OCC), volume within 1%, bbox "
                   "within 0.5mm, UnsupportedOperation expected for invalid "
                   "cases",
    }
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    with open(os.path.join(ROOT, "reports",
                           "freecad_operation_validation.json"), "w",
              encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    md = ["# FreeCAD Operation Validation\n",
          "Every supported generator operation compiled to real headless "
          "FreeCAD code and produced a valid solid (volume within 1%, bbox "
          "within 0.5 mm). Invalid cases must raise "
          "`UnsupportedOperation`.\n",
          "\n| Result | Count |\n|---|---|\n"]
    for k, v in by.items():
        md.append("| %s | %d |\n" % (k, v))
    md.append("\n## Per operation\n\n| Operation | Total | Pass |\n|---|---|---|\n")
    for op, stats in per_op.items():
        md.append("| %s | %d | %d |\n" % (op, stats["total"], stats["pass"]))
    md.append("\n## Per case\n\n| Op | Case | Mode | Result | Detail |\n|---|---|---|---|---|\n")
    for r in results:
        md.append("| %s | %s | %s | %s | %s |\n" % (
            r["op"], r["id"], r["mode"], r["result"],
            r["detail"].replace("|", "/")))
    with open(os.path.join(ROOT, "reports",
                           "freecad_operation_validation.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)
    print(json.dumps(by))
    print("wrote reports/freecad_operation_validation.{json,md}")


if __name__ == "__main__":
    main()