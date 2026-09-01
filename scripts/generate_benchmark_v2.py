# -*- coding: utf-8 -*-
"""Generate benchmark_v2 candidates (Phase C).

Three generalization test types, each >= 50 examples, all with executable
FreeCAD code and unique instructions:

  TEST-A  parameter generalization    same 10 design families, dimensions
                                      pushed OUTSIDE the seed-42 training
                                      ranges, fresh seed -> unseen records
  TEST-B  composition generalization  existing primitive ops in NOVEL
                                      combinations never used in training
  TEST-C  operation generalization    ops that never appear in the original
                                      benchmark: add_pad, add_pocket,
                                      add_hole, add_revolve, add_loft,
                                      add_sweep, add_fillet, add_chamfer,
                                      add_polar_pattern, add_linear_pattern,
                                      mirror_object, common/common_many

Candidates carry freecad_code and are measured + leak-filtered afterwards by
scripts/validate_benchmark_v2.py (run with FreeCAD's python), which writes the
final data/benchmark_v2/test.jsonl and reports/benchmark_v2_report.*
"""

import json
import math
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generators.freecad_generator import generate  # noqa: E402

OUT = os.path.join(ROOT, "data", "benchmark_v2")


def _rng(seed):
    return random.Random(seed)


def _ri(r, lo, hi):
    return r.randint(lo, hi)


def _rf(r, lo, hi, step=0.5):
    return round(r.uniform(lo, hi) / step) * step


def _base(part, category, test_type):
    return {
        "part": part,
        "source": {"kind": "synthetic", "file": "", "category": category,
                   "keywords": [category, test_type], "content_hash": ""},
        "parameters": {},
        "coordinate_systems": [],
        "sketches": [],
        "operations": [],
        "dependencies": {},
        "transformations": [],
        "patterns": [],
        "materials": "unknown",
        "expected_geometry": {
            "bounding_box": {"xmin": "unknown", "ymin": "unknown",
                             "zmin": "unknown", "xmax": "unknown",
                             "ymax": "unknown", "zmax": "unknown",
                             "length_x": "unknown", "length_y": "unknown",
                             "length_z": "unknown"},
            "volume": "unknown", "surface_area": "unknown",
            "center_of_mass": "unknown", "feature_count": 0, "hole_count": 0},
        "instruction": "",
        "cad_plan": [],
        "freecad_code": "unknown",
        "meta": {"test_type": test_type},
    }


# ---------------------------------------------------------------------------
# TEST-A: parameter generalization (ranges beyond seed-42 training ranges)
# ---------------------------------------------------------------------------

def _param_family(r, idx, tag):
    """One extended-range family instance. Mirrors generate_dataset families
    but with ranges pushed past the training max."""
    fam = tag
    if fam == "mounting_plate":
        length = _ri(r, 200, 400)
        width = _ri(r, 120, 250)
        thickness = _ri(r, 20, 40)
        edge = 15
        hole_d = _ri(r, 8, min(24, min(length, width) - 2 * edge - 2))
        hr = hole_d / 2.0
        ops = [{"type": "create_box", "name": "base", "parameters":
                {"length": float(length), "width": float(width),
                 "height": float(thickness)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        for cx, cy in ((edge, edge), (length - edge, edge),
                       (edge, width - edge), (length - edge, width - edge)):
            ops.append({"type": "create_cylinder", "name": "hole",
                        "parameters": {"radius": hr, "height": float(thickness)},
                        "placement": {"position": [float(cx), float(cy), 0],
                                      "rotation": "unknown"}})
        ops.append({"type": "cut", "name": "plate", "parameters": {},
                    "booleans": ["base", "hole", "hole", "hole", "hole"],
                    "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
        params = {"length": float(length), "width": float(width),
                  "thickness": float(thickness),
                  "hole_diameter": float(hole_d)}
        ins = ("Create an oversized mounting plate {length} mm long, {width} mm "
               "wide and {thickness} mm thick with four {hole_diameter} mm "
               "bolt holes, one at each corner.")
    elif fam == "flange":
        radius = _ri(r, 100, 200)
        thickness = _ri(r, 20, 40)
        count = r.choice([8, 8, 12])
        bolt_r = radius - 12
        hole_d = _ri(r, 8, max(8, min(20, int(2 * (bolt_r - 4)))))
        hr = hole_d / 2.0
        ops = [{"type": "create_cylinder", "name": "flange", "parameters":
                {"radius": float(radius), "height": float(thickness)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        for i in range(count):
            ang = 2 * math.pi * i / count
            ops.append({"type": "create_cylinder", "name": "bolt_hole",
                        "parameters": {"radius": hr, "height": float(thickness)},
                        "placement": {
                            "position": [float(bolt_r * math.cos(ang)),
                                         float(bolt_r * math.sin(ang)), 0],
                            "rotation": "unknown"}})
        ops.append({"type": "cut", "name": "flange", "parameters": {},
                    "booleans": ["flange"] + ["bolt_hole"] * count,
                    "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
        params = {"outer_radius": float(radius), "thickness": float(thickness),
                  "hole_diameter": float(hole_d),
                  "bolt_circle_radius": float(bolt_r), "hole_count": count}
        ins = ("Design a large flange, {outer_radius} mm radius, {thickness} mm "
               "thick, with {hole_count} evenly spaced {hole_diameter} mm holes "
               "on a {bolt_circle_radius} mm bolt circle.")
    elif fam == "shaft":
        radius = _ri(r, 30, 60)
        length = _ri(r, 200, 500)
        ops = [{"type": "create_cylinder", "name": "shaft", "parameters":
                {"radius": float(radius), "height": float(length)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"radius": float(radius), "length": float(length)}
        ins = ("Create a long solid shaft with {radius} mm radius and {length} "
               "mm length.")
    elif fam == "pipe":
        outer = _ri(r, 50, 120)
        inner = _ri(r, 40, max(40, outer - 5))
        length = _ri(r, 200, 500)
        ops = [{"type": "create_cylinder", "name": "outer", "parameters":
                {"radius": float(outer), "height": float(length)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "create_cylinder", "name": "inner", "parameters":
                {"radius": float(inner), "height": float(length)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "cut", "name": "pipe", "parameters": {},
                "booleans": ["outer", "inner"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"outer_radius": float(outer), "inner_radius": float(inner),
                  "length": float(length)}
        ins = ("Build a long hollow pipe with {outer_radius} mm outer radius, "
               "{inner_radius} mm inner radius and {length} mm length.")
    elif fam == "hollow_box":
        length = _ri(r, 150, 300)
        width = _ri(r, 150, 300)
        height = _ri(r, 100, 200)
        wall = _ri(r, 10, 30)
        ops = [{"type": "create_box", "name": "outer", "parameters":
                {"length": float(length), "width": float(width),
                 "height": float(height)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "create_box", "name": "inner", "parameters":
                {"length": float(max(1, length - 2 * wall)),
                 "width": float(max(1, width - 2 * wall)),
                 "height": float(max(1, height - 2 * wall))},
                "placement": {"position": [float(wall), float(wall), float(wall)],
                              "rotation": "unknown"}},
               {"type": "cut", "name": "shell", "parameters": {},
                "booleans": ["outer", "inner"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"length": float(length), "width": float(width),
                  "height": float(height), "wall_thickness": float(wall)}
        ins = ("Design a large hollow enclosure {length} x {width} x {height} "
               "mm with {wall_thickness} mm walls.")
    elif fam == "dumbbell":
        sphere_r = _ri(r, 25, 60)
        bar_r = _ri(r, 10, 25)
        bar_len = _ri(r, 100, 300)
        half = (bar_len + 2 * sphere_r) / 2.0
        ops = [{"type": "create_cylinder", "name": "bar", "parameters":
                {"radius": float(bar_r), "height": float(bar_len + 2 * sphere_r)},
                "placement": {"position": [float(-half), 0, 0],
                              "rotation": {"axis": [1, 0, 0], "angle": 90}}},
               {"type": "create_sphere", "name": "weight1", "parameters":
                {"radius": float(sphere_r)},
                "placement": {"position": [float(bar_len / 2), 0, 0],
                              "rotation": "unknown"}},
               {"type": "create_sphere", "name": "weight2", "parameters":
                {"radius": float(sphere_r)},
                "placement": {"position": [float(-bar_len / 2), 0, 0],
                              "rotation": "unknown"}},
               {"type": "fuse_many", "name": "dumbbell", "parameters": {},
                "booleans": ["bar", "weight1", "weight2"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"sphere_radius": float(sphere_r), "bar_radius": float(bar_r),
                  "bar_length": float(bar_len)}
        ins = ("Create a heavyweight dumbbell: two {sphere_radius} mm spheres "
               "joined by a {bar_radius} mm radius, {bar_length} mm long bar.")
    elif fam == "table":
        top_l = _ri(r, 400, 800)
        top_w = _ri(r, 400, 800)
        top_h = _ri(r, 15, 30)
        leg_r = _ri(r, 12, 25)
        leg_h = _ri(r, 150, 400)
        inset = 30
        ops = []
        for x, y in ((inset, inset), (top_l - inset, inset),
                     (inset, top_w - inset), (top_l - inset, top_w - inset)):
            ops.append({"type": "create_cylinder", "name": "leg", "parameters":
                        {"radius": float(leg_r), "height": float(leg_h)},
                        "placement": {"position": [float(x), float(y), 0],
                                      "rotation": "unknown"}})
        ops.append({"type": "create_box", "name": "top", "parameters":
                    {"length": float(top_l), "width": float(top_w),
                     "height": float(top_h)},
                    "placement": {"position": [0, 0, float(leg_h)],
                                  "rotation": "unknown"}})
        ops.append({"type": "fuse_many", "name": "table", "parameters": {},
                    "booleans": ["leg", "leg", "leg", "leg", "top"],
                    "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
        params = {"top_length": float(top_l), "top_width": float(top_w),
                  "top_thickness": float(top_h), "leg_radius": float(leg_r),
                  "leg_height": float(leg_h)}
        ins = ("Build a large work table with a {top_length} x {top_width} x "
               "{top_thickness} mm top and four {leg_radius} mm radius legs, "
               "{leg_height} mm tall, at the corners.")
    elif fam == "bracket":
        base_l = _ri(r, 150, 350)
        base_w = _ri(r, 60, 120)
        thickness = _ri(r, 15, 30)
        arm_h = _ri(r, 150, 350)
        hole_d = _ri(r, 8, min(14, min(base_w, thickness) - 1))
        hr = hole_d / 2.0
        ops = [{"type": "create_box", "name": "base", "parameters":
                {"length": float(base_l), "width": float(base_w),
                 "height": float(thickness)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "create_box", "name": "arm", "parameters":
                {"length": float(thickness), "width": float(base_w),
                 "height": float(arm_h)},
                "placement": {"position": [float(base_l - thickness), 0, 0],
                              "rotation": "unknown"}},
               {"type": "create_cylinder", "name": "hole", "parameters":
                {"radius": float(hr), "height": float(thickness)},
                "placement": {"position": [float(base_l / 2),
                                           float(base_w / 2), 0],
                              "rotation": "unknown"}},
               {"type": "fuse_many", "name": "bracket_body", "parameters": {},
                "booleans": ["base", "arm"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "cut", "name": "bracket", "parameters": {},
                "booleans": ["bracket_body", "hole"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"base_length": float(base_l), "base_width": float(base_w),
                  "thickness": float(thickness), "arm_height": float(arm_h),
                  "hole_diameter": float(hole_d)}
        ins = ("Create a large corner bracket with a {base_length} mm base, "
               "{base_width} mm wide, {thickness} mm thick, an {arm_height} mm "
               "vertical arm and one {hole_diameter} mm hole.")
    elif fam == "cone":
        r1 = _ri(r, 40, 100)
        r2 = _ri(r, 5, max(5, r1 - 10))
        height = _ri(r, 60, 150)
        ops = [{"type": "create_cone", "name": "cone", "parameters":
                {"radius1": float(r1), "radius2": float(r2),
                 "height": float(height)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"radius1": float(r1), "radius2": float(r2),
                  "height": float(height)}
        ins = ("Create a large cone, {radius1} mm bottom radius, {radius2} mm "
               "top radius and {height} mm height.")
    elif fam == "washer":
        outer = _ri(r, 40, 100)
        inner = _ri(r, 10, max(10, outer - 5))
        thickness = _ri(r, 8, 20)
        ops = [{"type": "create_cylinder", "name": "outer", "parameters":
                {"radius": float(outer), "height": float(thickness)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "create_cylinder", "name": "inner", "parameters":
                {"radius": float(inner), "height": float(thickness)},
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
               {"type": "cut", "name": "washer", "parameters": {},
                "booleans": ["outer", "inner"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
        params = {"outer_radius": float(outer), "inner_radius": float(inner),
                  "thickness": float(thickness)}
        ins = ("Build a thick washer disc with {outer_radius} mm outer radius, "
               "{inner_radius} mm bore and {thickness} mm thickness.")
    else:
        raise ValueError(fam)
    rec = _base("benchmark_a_%s_%03d" % (fam, idx), fam, "param")
    rec["parameters"] = params
    rec["operations"] = ops
    rec["instruction"] = ins
    rec["freecad_code"] = generate(rec)
    return rec


# ---------------------------------------------------------------------------
# TEST-B: composition generalization (novel primitive combinations)
# ---------------------------------------------------------------------------

def _comp_plate_two_holes(r, idx):
    l, w, t = _ri(r, 60, 180), _ri(r, 40, 120), _ri(r, 4, 15)
    hr = _ri(r, 3, min(12, min(w, l) // 3 - 1))
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(l), "width": float(w), "height": float(t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    for x in (l / 2 - 20, l / 2 + 20):
        ops.append({"type": "create_cylinder", "name": "hole", "parameters":
                    {"radius": float(hr), "height": float(t)},
                    "placement": {"position": [float(x), float(w / 2), 0],
                                  "rotation": "unknown"}})
    ops.append({"type": "cut", "name": "plate", "parameters": {},
                "booleans": ["base", "hole", "hole"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
    rec = _base("benchmark_b_plate_2hole_%03d" % idx, "plate_two_holes",
                "composition")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "thickness": float(t), "hole_radius": float(hr)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a rectangular plate {length} x {width} x "
                          "{thickness} mm with two {hole_radius} mm radius "
                          "holes, one on each side of the center line.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_ell(r, idx):
    base_l, base_w, t = _ri(r, 120, 300), _ri(r, 30, 80), _ri(r, 5, 15)
    arm_h = _ri(r, 120, 300)
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(base_l), "width": float(base_w),
             "height": float(t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "arm", "parameters":
            {"length": float(t), "width": float(base_w), "height": float(arm_h)},
            "placement": {"position": [float(base_l - t), 0, 0],
                          "rotation": "unknown"}},
           {"type": "fuse_many", "name": "ell", "parameters": {},
            "booleans": ["base", "arm"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_ell_%03d" % idx, "ell_bracket", "composition")
    rec["parameters"] = {"base_length": float(base_l), "base_width": float(base_w),
                         "thickness": float(t), "arm_height": float(arm_h)}
    rec["operations"] = ops
    rec["instruction"] = ("Design an L-shaped support: a {base_length} x "
                          "{base_width} mm base, {thickness} mm thick, with a "
                          "{thickness} mm thick vertical arm {arm_height} mm "
                          "tall fused at one end.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_ring_pedestal(r, idx):
    ring_r, ring_t = _ri(r, 40, 90), _ri(r, 5, 15)
    bore = _ri(r, 5, max(5, ring_r - 4))
    ped_r, ped_h = _ri(r, 8, 20), _ri(r, 30, 80)
    ops = [{"type": "create_cylinder", "name": "ring_outer", "parameters":
            {"radius": float(ring_r), "height": float(ring_t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_cylinder", "name": "ring_inner", "parameters":
            {"radius": float(bore), "height": float(ring_t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "cut", "name": "ring", "parameters": {},
            "booleans": ["ring_outer", "ring_inner"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_cylinder", "name": "pedestal", "parameters":
            {"radius": float(ped_r), "height": float(ped_h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "fuse_many", "name": "assembly", "parameters": {},
            "booleans": ["ring", "pedestal"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_ring_pedestal_%03d" % idx, "ring_pedestal",
                "composition")
    rec["parameters"] = {"ring_radius": float(ring_r),
                         "ring_thickness": float(ring_t),
                         "bore_radius": float(bore),
                         "pedestal_radius": float(ped_r),
                         "pedestal_height": float(ped_h)}
    rec["operations"] = ops
    rec["instruction"] = ("Make a ring with outer radius {ring_radius} mm, "
                          "{ring_thickness} mm thick, bore {bore_radius} mm, "
                          "fused onto a {pedestal_radius} mm radius, "
                          "{pedestal_height} mm tall pedestal.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_box_window(r, idx):
    l, w, h = _ri(r, 80, 200), _ri(r, 80, 200), _ri(r, 20, 60)
    frame = _ri(r, 5, 20)
    inner_l, inner_w = max(1, l - 2 * frame), max(1, w - 2 * frame)
    ops = [{"type": "create_box", "name": "outer", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "window", "parameters":
            {"length": float(inner_l), "width": float(inner_w),
             "height": float(h)},
            "placement": {"position": [float(frame), float(frame), 0],
                          "rotation": "unknown"}},
           {"type": "cut", "name": "frame_box", "parameters": {},
            "booleans": ["outer", "window"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_window_frame_%03d" % idx, "window_frame",
                "composition")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "height": float(h), "frame_width": float(frame)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a rectangular frame: outer box {length} x "
                          "{width} x {height} mm with a {frame_width} mm wide "
                          "wall all around a through window.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_stool(r, idx):
    top_r, top_h = _ri(r, 40, 90), _ri(r, 5, 15)
    leg_r, leg_h = _ri(r, 6, 15), _ri(r, 60, 150)
    radius = top_r - 5
    ops = []
    for i in range(3):
        ang = 2 * math.pi * i / 3
        ops.append({"type": "create_cylinder", "name": "leg", "parameters":
                    {"radius": float(leg_r), "height": float(leg_h)},
                    "placement": {
                        "position": [float(radius * math.cos(ang)),
                                     float(radius * math.sin(ang)), 0],
                        "rotation": "unknown"}})
    ops.append({"type": "create_cylinder", "name": "seat", "parameters":
                {"radius": float(top_r), "height": float(top_h)},
                "placement": {"position": [0, 0, float(leg_h)],
                              "rotation": "unknown"}})
    ops.append({"type": "fuse_many", "name": "stool", "parameters": {},
                "booleans": ["leg", "leg", "leg", "seat"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
    rec = _base("benchmark_b_stool_%03d" % idx, "stool", "composition")
    rec["parameters"] = {"seat_radius": float(top_r), "seat_thickness": float(top_h),
                         "leg_radius": float(leg_r), "leg_height": float(leg_h)}
    rec["operations"] = ops
    rec["instruction"] = ("Build a three-legged stool: a round seat "
                          "{seat_radius} mm radius, {seat_thickness} mm thick, "
                          "on three {leg_radius} mm radius legs {leg_height} "
                          "mm tall.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_cross(r, idx):
    a_l, a_w, a_t = _ri(r, 60, 150), _ri(r, 15, 40), _ri(r, 5, 15)
    b_l = a_l
    ops = [{"type": "create_box", "name": "bar1", "parameters":
            {"length": float(a_l), "width": float(a_w), "height": float(a_t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "bar2", "parameters":
            {"length": float(b_l), "width": float(a_w), "height": float(a_t)},
            "placement": {"position": [0, 0, 0],
                          "rotation": {"axis": [0, 0, 1], "angle": 90}}},
           {"type": "fuse_many", "name": "cross", "parameters": {},
            "booleans": ["bar1", "bar2"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_cross_%03d" % idx, "cross", "composition")
    rec["parameters"] = {"bar_length": float(a_l), "bar_width": float(a_w),
                         "bar_thickness": float(a_t)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a plus-shaped cross from two identical bars "
                          "{bar_length} mm long, {bar_width} mm wide and "
                          "{bar_thickness} mm thick, rotated 90 degrees and "
                          "fused.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_tiered(r, idx):
    bl, bw, bh = _ri(r, 80, 200), _ri(r, 80, 200), _ri(r, 15, 40)
    tl, tw, th = _ri(r, 40, 120), _ri(r, 40, 120), _ri(r, 15, 40)
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(bl), "width": float(bw), "height": float(bh)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "top", "parameters":
            {"length": float(tl), "width": float(tw), "height": float(th)},
            "placement": {"position": [float((bl - tl) / 2),
                                       float((bw - tw) / 2), float(bh)],
                          "rotation": "unknown"}},
           {"type": "fuse_many", "name": "tiered", "parameters": {},
            "booleans": ["base", "top"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_tiered_%03d" % idx, "tiered_block", "composition")
    rec["parameters"] = {"base_length": float(bl), "base_width": float(bw),
                         "base_height": float(bh), "top_length": float(tl),
                         "top_width": float(tw), "top_height": float(th)}
    rec["operations"] = ops
    rec["instruction"] = ("Build a two-tier block: a {base_length} x "
                          "{base_width} x {base_height} mm base with a "
                          "{top_length} x {top_width} x {top_height} mm block "
                          "centered on top and fused.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_box_cone(r, idx):
    bl, bw, bh = _ri(r, 40, 100), _ri(r, 40, 100), _ri(r, 10, 30)
    r1, r2, h = _ri(r, 20, 50), _ri(r, 3, 10), _ri(r, 30, 80)
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(bl), "width": float(bw), "height": float(bh)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_cone", "name": "spike", "parameters":
            {"radius1": float(r1), "radius2": float(r2), "height": float(h)},
            "placement": {"position": [float(bl / 2), float(bw / 2), float(bh)],
                          "rotation": "unknown"}},
           {"type": "fuse_many", "name": "box_cone", "parameters": {},
            "booleans": ["base", "spike"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_box_cone_%03d" % idx, "box_cone", "composition")
    rec["parameters"] = {"base_length": float(bl), "base_width": float(bw),
                         "base_height": float(bh), "cone_radius": float(r1),
                         "cone_top_radius": float(r2), "cone_height": float(h)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a block {base_length} x {base_width} x "
                          "{base_height} mm with a cone on top: bottom radius "
                          "{cone_radius} mm, top radius {cone_top_radius} mm, "
                          "{cone_height} mm tall, fused together.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_cylinder_block_slot(r, idx):
    cyl_r, cyl_h = _ri(r, 20, 60), _ri(r, 30, 80)
    slot_l, slot_w = _ri(r, 10, 25), _ri(r, 5, 12)
    ops = [{"type": "create_cylinder", "name": "block", "parameters":
            {"radius": float(cyl_r), "height": float(cyl_h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "slot", "parameters":
            {"length": float(slot_l), "width": float(slot_w),
             "height": float(cyl_h)},
            "placement": {"position": [0, float(cyl_r + slot_w / 2 - 1), 0],
                          "rotation": "unknown"}},
           {"type": "cut", "name": "slotted", "parameters": {},
            "booleans": ["block", "slot"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_cylinder_slot_%03d" % idx, "slotted_cylinder",
                "composition")
    rec["parameters"] = {"cylinder_radius": float(cyl_r),
                         "cylinder_height": float(cyl_h),
                         "slot_length": float(slot_l), "slot_width": float(slot_w)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a cylinder {cylinder_radius} mm radius and "
                          "{cylinder_height} mm high with a rectangular slot "
                          "{slot_length} mm long and {slot_width} mm wide cut "
                          "through one side.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_plus_holes(r, idx):
    l, w, t = _ri(r, 60, 160), _ri(r, 30, 80), _ri(r, 4, 12)
    hr = _ri(r, 4, min(12, min(l, w) // 3 - 1))
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(l), "width": float(w), "height": float(t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_cylinder", "name": "hole", "parameters":
            {"radius": float(hr), "height": float(t)},
            "placement": {"position": [float(l / 4), float(w / 2), 0],
                          "rotation": "unknown"}},
           {"type": "create_cylinder", "name": "hole", "parameters":
            {"radius": float(hr), "height": float(t)},
            "placement": {"position": [float(3 * l / 4), float(w / 2), 0],
                          "rotation": "unknown"}},
           {"type": "cut", "name": "plate", "parameters": {},
            "booleans": ["base", "hole", "hole"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_plate_center_%03d" % idx, "plate_two_holes",
                "composition")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "thickness": float(t), "hole_radius": float(hr)}
    rec["operations"] = ops
    rec["instruction"] = ("Design a {length} x {width} x {thickness} mm plate "
                          "with two {hole_radius} mm radius holes spaced along "
                          "its center line.")
    rec["freecad_code"] = generate(rec)
    return rec


def _comp_double_wall(r, idx):
    l, w, h = _ri(r, 60, 150), _ri(r, 40, 100), _ri(r, 20, 60)
    wall = _ri(r, 3, 10)
    ops = [{"type": "create_box", "name": "outer", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "inner", "parameters":
            {"length": float(max(1, l - 2 * wall)),
             "width": float(max(1, w - 2 * wall)),
             "height": float(max(1, h - 2 * wall))},
            "placement": {"position": [float(wall), float(wall), float(wall)],
                          "rotation": "unknown"}},
           {"type": "cut", "name": "shell", "parameters": {},
            "booleans": ["outer", "inner"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_b_box_shell_%03d" % idx, "box_shell", "composition")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "height": float(h), "wall_thickness": float(wall)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a {length} x {width} x {height} mm box with "
                          "{wall_thickness} mm thick walls.")
    rec["freecad_code"] = generate(rec)
    return rec


COMPOSITION_BUILDERS = [
    _comp_plate_two_holes, _comp_ell, _comp_ring_pedestal, _comp_box_window,
    _comp_stool, _comp_cross, _comp_tiered, _comp_box_cone,
    _comp_cylinder_block_slot, _comp_plus_holes, _comp_double_wall,
]


# ---------------------------------------------------------------------------
# TEST-C: operation generalization (ops never seen in the original benchmark)
# ---------------------------------------------------------------------------

def _sk_rect(name, length, width, cx=0.0, cy=0.0):
    x0, y0 = cx - length / 2.0, cy - width / 2.0
    return {"name": name, "plane": "XY_Plane", "geometry": [
        {"type": "line", "points": [[x0, y0], [x0 + length, y0]]},
        {"type": "line", "points": [[x0 + length, y0], [x0 + length, y0 + width]]},
        {"type": "line", "points": [[x0 + length, y0 + width], [x0, y0 + width]]},
        {"type": "line", "points": [[x0, y0 + width], [x0, y0]]},
    ], "constraints": []}


def _sk_circle(name, radius, cx=0.0, cy=0.0):
    return {"name": name, "plane": "XY_Plane", "geometry": [
        {"type": "circle", "center": [cx, cy, 0.0], "radius": radius}],
        "constraints": []}


def _sk_poly(name, pts):
    return {"name": name, "plane": "XY_Plane", "geometry": [
        {"type": "polyline", "points": pts}], "constraints": []}


def _op_rect_pad(r, idx, slug="plain", fillet=None, chamfer=None, hole=None,
                 pocket=None, pattern=None):
    l, w, t = _ri(r, 60, 180), _ri(r, 40, 120), _ri(r, 4, 15)
    ops = [{"type": "sketch_rectangle", "name": "Sketch",
            "parameters": {"length": float(l), "width": float(w)}},
           {"type": "add_pad", "name": "Pad", "parameters":
            {"length": float(t), "sketch": "Sketch"}}]
    op_names = ["Sketch", "Pad"]
    if hole:
        hr = _ri(r, 3, max(3, min(l, w) // 4 - 1))
        ops.append({"type": "sketch_circle", "name": "HoleSketch",
                    "parameters": {"radius": float(hr), "cx": float(l / 4),
                                   "cy": float(w / 2)}})
        ops.append({"type": "add_hole", "name": "Hole", "parameters":
                    {"radius": float(hr), "depth": float(t), "sketch": "HoleSketch"}})
        op_names += ["HoleSketch", "Hole"]
    if pocket:
        pr = _ri(r, 3, max(3, min(l, w) // 4 - 1))
        pd = _ri(r, 2, max(2, t - 1))
        ops.append({"type": "sketch_circle", "name": "PocketSketch",
                    "parameters": {"radius": float(pr), "cx": -float(l / 4),
                                   "cy": float(w / 2)}})
        ops.append({"type": "add_pocket", "name": "Pocket", "parameters":
                    {"length": float(pd), "sketch": "PocketSketch"}})
        op_names += ["PocketSketch", "Pocket"]
    if fillet:
        fr = _rf(r, 1.0, min(4.0, min(l, w) / 8), 0.5)
        ops.append({"type": "add_fillet", "name": "Fillet", "parameters":
                    {"radius": float(fr)}})
        op_names.append("Fillet")
    if chamfer:
        cs = _rf(r, 0.5, min(3.0, t / 2), 0.5)
        ops.append({"type": "add_chamfer", "name": "Chamfer", "parameters":
                    {"size": float(cs)}})
        op_names.append("Chamfer")
    if pattern:
        occ = _ri(r, 3, 5)
        span = _ri(r, 60, 140)
        ops.append({"type": "add_linear_pattern", "name": "Pattern",
                    "parameters": {"occurrences": occ, "length": float(span),
                                   "direction": [1, 0, 0]}})
        op_names.append("Pattern")
    rec = _base("benchmark_c_pad_%s_%03d" % (slug, idx), "pad_plate",
                "operation")
    params = {"length": float(l), "width": float(w), "thickness": float(t)}
    tags = []
    if hole:
        params["hole_radius"] = float(hr)
        tags.append("hole")
    if pocket:
        params["pocket_radius"] = float(pr)
        params["pocket_depth"] = float(pd)
        tags.append("pocket")
    if fillet:
        params["fillet_radius"] = float(fr)
        tags.append("fillet")
    if chamfer:
        params["chamfer_size"] = float(cs)
        tags.append("chamfer")
    if pattern:
        params["pattern_count"] = occ
        params["pattern_length"] = float(span)
        tags.append("pattern")
    rec["parameters"] = params
    rec["operations"] = ops
    rec["sketches"] = []
    feat = ", ".join(tags) if tags else "no extra features"
    rec["instruction"] = ("Sketch a {length} x {width} mm rectangle and pad it "
                          "{thickness} mm, %s." % feat)
    rec["freecad_code"] = generate(rec)
    return rec


def _op_pad_hole_combo(r, idx):
    return _op_rect_pad(r, idx, slug="hole", hole=True)


def _op_pad_pocket(r, idx):
    return _op_rect_pad(r, idx, slug="pocket", pocket=True)


def _op_pad_fillet(r, idx):
    return _op_rect_pad(r, idx, slug="fillet", fillet=True)


def _op_pad_chamfer(r, idx):
    return _op_rect_pad(r, idx, slug="chamfer", chamfer=True)


def _op_pad_hole_pocket(r, idx):
    return _op_rect_pad(r, idx, slug="hole_pocket", hole=True, pocket=True)


def _op_pad_pattern(r, idx):
    return _op_rect_pad(r, idx, slug="pattern", pattern=True)


def _op_revolve(r, idx, partial=False, slug="revolve"):
    outer = _ri(r, 12, 40)
    inner = _ri(r, 3, max(3, outer - 5))
    h = _ri(r, 20, 60)
    ang = 180 if partial else 360
    pts = [[float(inner), 0, 0], [float(outer), 0, 0],
           [float(outer), 0, float(h)], [float(inner), 0, float(h)],
           [float(inner), 0, 0]]
    ops = [{"type": "sketch", "name": "Profile", "parameters": {}},
           {"type": "add_revolve", "name": "Revolution", "parameters":
            {"angle": ang, "sketch": "Profile"}}]
    rec = _base("benchmark_c_%s_%03d" % (slug, idx), "revolved_funnel",
                "operation")
    rec["parameters"] = {"outer_radius": float(outer), "inner_radius": float(inner),
                         "height": float(h), "angle": ang}
    rec["operations"] = ops
    rec["sketches"] = [_sk_poly("Profile", pts)]
    rec["instruction"] = ("Revolve the trapezoid profile between radii "
                          "{inner_radius} and {outer_radius} mm, {height} mm "
                          "tall, %d degrees about the axis to form a funnel."
                          % ang)
    rec["freecad_code"] = generate(rec)
    return rec


def _op_revolve_partial(r, idx):
    return _op_revolve(r, idx, partial=True, slug="revolve_180")


def _op_loft(r, idx):
    r1, r2, h = _ri(r, 8, 20), _ri(r, 15, 35), _ri(r, 20, 60)
    ops = [{"type": "sketch", "name": "S1", "parameters": {}},
           {"type": "sketch", "name": "S2", "parameters": {}},
           {"type": "add_loft", "name": "Loft", "parameters":
            {"sections": ["S1", "S2"]}}]
    rec = _base("benchmark_c_loft_%03d" % idx, "lofted_cone", "operation")
    rec["parameters"] = {"bottom_radius": float(r1), "top_radius": float(r2),
                         "height": float(h)}
    rec["operations"] = ops
    rec["sketches"] = [_sk_circle("S1", r1), _sk_circle("S2", r2, 0, h)]
    rec["instruction"] = ("Loft a solid between a circle of radius "
                          "{bottom_radius} mm and a circle of radius "
                          "{top_radius} mm, {height} mm apart.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_sweep(r, idx):
    prof_r = _ri(r, 4, 10)
    path_l = _ri(r, 40, 120)
    ops = [{"type": "sketch", "name": "Profile", "parameters": {}},
           {"type": "sketch", "name": "Path", "parameters": {}},
           {"type": "add_sweep", "name": "Sweep", "parameters":
            {"profile": "Profile", "path": "Path"}}]
    rec = _base("benchmark_c_sweep_%03d" % idx, "swept_bar", "operation")
    rec["parameters"] = {"profile_radius": float(prof_r), "length": float(path_l)}
    rec["operations"] = ops
    rec["sketches"] = [_sk_circle("Profile", prof_r),
                       _sk_poly("Path", [[0, 0, 0], [0, 0, path_l]])]
    rec["instruction"] = ("Sweep a circle of radius {profile_radius} mm along "
                          "a straight {length} mm path to make a bar.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_polar_holes(r, idx):
    disk_r, t = _ri(r, 40, 90), _ri(r, 4, 12)
    hr = _ri(r, 3, max(3, disk_r // 5))
    occ = r.choice([4, 6, 8])
    bolt_r = disk_r - 8
    ops = [{"type": "create_cylinder", "name": "disk", "parameters":
            {"radius": float(disk_r), "height": float(t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_cylinder", "name": "hole", "parameters":
            {"radius": float(hr), "height": float(t)},
            "placement": {"position": [float(bolt_r), 0, 0],
                          "rotation": "unknown"}},
           {"type": "add_polar_pattern", "name": "HolePattern", "parameters":
            {"occurrences": occ, "angle": 360, "axis": [0, 0, 1],
             "center": [0, 0, 0]}},
           {"type": "cut", "name": "flange", "parameters": {},
            "booleans": ["disk", "HolePattern"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_c_polar_holes_%03d" % idx, "polar_hole_disk",
                "operation")
    rec["parameters"] = {"disk_radius": float(disk_r), "thickness": float(t),
                         "hole_radius": float(hr), "occurrences": occ,
                         "bolt_circle_radius": float(bolt_r)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a disk {disk_radius} mm radius, {thickness} "
                          "mm thick, with {occurrences} holes of radius "
                          "{hole_radius} mm arranged in a polar pattern on a "
                          "{bolt_circle_radius} mm circle, then cut them out.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_linear_holes(r, idx):
    l, w, t = _ri(r, 80, 200), _ri(r, 30, 60), _ri(r, 4, 10)
    hr = _ri(r, 3, max(3, w // 4 - 1))
    occ = r.choice([3, 4, 5])
    span = _ri(r, 50, 160)
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(l), "width": float(w), "height": float(t)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_cylinder", "name": "hole", "parameters":
            {"radius": float(hr), "height": float(t)},
            "placement": {"position": [0, float(w / 2), 0],
                          "rotation": "unknown"}},
           {"type": "add_linear_pattern", "name": "HolePattern", "parameters":
            {"occurrences": occ, "length": float(span), "direction": [1, 0, 0]}},
           {"type": "cut", "name": "plate", "parameters": {},
            "booleans": ["base", "HolePattern"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_c_linear_holes_%03d" % idx, "linear_hole_plate",
                "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "thickness": float(t), "hole_radius": float(hr),
                         "occurrences": occ, "pattern_length": float(span)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a {length} x {width} x {thickness} mm plate "
                          "with {occurrences} holes of radius {hole_radius} mm "
                          "spread over {pattern_length} mm in a linear pattern "
                          "and cut out.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_mirror(r, idx):
    l, w, t = _ri(r, 20, 60), _ri(r, 20, 60), _ri(r, 4, 12)
    gap = _ri(r, 5, 20)
    ops = [{"type": "create_box", "name": "half", "parameters":
            {"length": float(l), "width": float(w), "height": float(t)},
            "placement": {"position": [float(gap), 0, 0], "rotation": "unknown"}},
           {"type": "mirror_object", "name": "mirrored", "parameters":
            {"plane": [1, 0, 0], "point": [0, 0, 0]}},
           {"type": "fuse_many", "name": "assy", "parameters": {},
            "booleans": ["half", "mirrored"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_c_mirror_%03d" % idx, "mirrored_pair", "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "thickness": float(t), "gap": float(gap)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a {length} x {width} x {thickness} mm block "
                          "at {gap} mm from the origin and mirror it across "
                          "the YZ plane, then fuse the pair.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_common(r, idx):
    l, w, h = _ri(r, 20, 60), _ri(r, 20, 60), _ri(r, 20, 60)
    off = _ri(r, 8, 20)
    ops = [{"type": "create_box", "name": "a", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "create_box", "name": "b", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [float(off), float(off), 0],
                          "rotation": "unknown"}},
           {"type": "common", "name": "inter", "parameters": {},
            "booleans": ["a", "b"],
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    rec = _base("benchmark_c_common_%03d" % idx, "boolean_common", "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "height": float(h), "offset": float(off)}
    rec["operations"] = ops
    rec["instruction"] = ("Create two identical {length} x {width} x {height} "
                          "mm blocks offset by {offset} mm in X and Y, then "
                          "take their common intersection.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_hole_through(r, idx):
    l, w, h = _ri(r, 40, 120), _ri(r, 30, 80), _ri(r, 10, 30)
    hr = _ri(r, 3, max(3, min(w, l) // 4 - 1))
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "add_hole", "name": "hole", "parameters":
            {"radius": float(hr), "depth": float(h), "through": True},
            "placement": {"position": [float(l / 2), float(w / 2), 0],
                          "rotation": "unknown"}}]
    rec = _base("benchmark_c_hole_through_%03d" % idx, "through_hole",
                "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "height": float(h), "hole_radius": float(hr)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a {length} x {width} x {height} mm block "
                          "with a {hole_radius} mm radius through-hole in the "
                          "center.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_pad_multi(r, idx):
    l, w, t = _ri(r, 80, 180), _ri(r, 40, 100), _ri(r, 4, 12)
    occ = r.choice([3, 4])
    hr = _ri(r, 3, max(3, min(l, w) // 5 - 1))
    span = _ri(r, 60, 140)
    ops = [{"type": "sketch_rectangle", "name": "Sketch",
            "parameters": {"length": float(l), "width": float(w)}},
           {"type": "add_pad", "name": "Pad", "parameters":
            {"length": float(t), "sketch": "Sketch"}},
           {"type": "sketch_circle", "name": "HoleSketch", "parameters":
            {"radius": float(hr), "cx": 0, "cy": float(w / 2)}},
           {"type": "add_hole", "name": "Hole", "parameters":
            {"radius": float(hr), "depth": float(t), "sketch": "HoleSketch"}},
           {"type": "add_linear_pattern", "name": "HolePattern", "parameters":
            {"occurrences": occ, "length": float(span), "direction": [1, 0, 0]}}]
    rec = _base("benchmark_c_pad_pattern_hole_%03d" % idx, "pad_pattern_hole",
                "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "thickness": float(t), "hole_radius": float(hr),
                         "occurrences": occ, "pattern_length": float(span)}
    rec["operations"] = ops
    rec["instruction"] = ("Pad a {length} x {width} mm rectangle to "
                          "{thickness} mm, add a {hole_radius} mm radius hole, "
                          "then repeat the hole {occurrences} times over "
                          "{pattern_length} mm with a linear pattern.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_fillet_box(r, idx):
    l, w, h = _ri(r, 30, 80), _ri(r, 30, 80), _ri(r, 15, 40)
    fr = _rf(r, 2.0, min(8.0, min(l, w, h) / 4), 0.5)
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "add_fillet", "name": "Fillet", "parameters":
            {"radius": float(fr)}}]
    rec = _base("benchmark_c_fillet_box_%03d" % idx, "filleted_block",
                "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "height": float(h), "fillet_radius": float(fr)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a {length} x {width} x {height} mm block and "
                          "fillet every edge with radius {fillet_radius} mm.")
    rec["freecad_code"] = generate(rec)
    return rec


def _op_chamfer_box(r, idx):
    l, w, h = _ri(r, 30, 80), _ri(r, 30, 80), _ri(r, 15, 40)
    cs = _rf(r, 1.0, min(5.0, min(l, w, h) / 6), 0.5)
    ops = [{"type": "create_box", "name": "base", "parameters":
            {"length": float(l), "width": float(w), "height": float(h)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
           {"type": "add_chamfer", "name": "Chamfer", "parameters":
            {"size": float(cs)}}]
    rec = _base("benchmark_c_chamfer_box_%03d" % idx, "chamfered_block",
                "operation")
    rec["parameters"] = {"length": float(l), "width": float(w),
                         "height": float(h), "chamfer_size": float(cs)}
    rec["operations"] = ops
    rec["instruction"] = ("Create a {length} x {width} x {height} mm block and "
                          "chamfer every edge with size {chamfer_size} mm.")
    rec["freecad_code"] = generate(rec)
    return rec


OPERATION_BUILDERS = [
    _op_pad_hole_combo, _op_pad_pocket, _op_pad_fillet, _op_pad_chamfer,
    _op_pad_hole_pocket, _op_pad_pattern, _op_revolve, _op_revolve_partial,
    _op_loft, _op_sweep, _op_polar_holes, _op_linear_holes, _op_mirror,
    _op_common, _op_hole_through, _op_pad_multi, _op_fillet_box,
    _op_chamfer_box,
]


def build_all(n_per_type=60):
    """Build candidate records for the three test types. Each builder is
    invoked n times with a fresh deterministic RNG per builder so results are
    reproducible, then de-duplicated by (instruction, op_sequence)."""
    candidates = []
    seen = set()
    for tag in ("mounting_plate", "flange", "shaft", "pipe", "hollow_box",
                "dumbbell", "table", "bracket", "cone", "washer"):
        for i in range(6):
            rec = _param_family(_rng(7000 + 10 * i + hash(tag) % 997), i, tag)
            key = (rec["instruction"], json.dumps(
                [(o["type"], o.get("parameters")) for o in rec["operations"]],
                sort_keys=True))
            if key not in seen:
                seen.add(key)
                candidates.append(rec)
    for builder in COMPOSITION_BUILDERS:
        for i in range(6):
            rec = builder(_rng(8000 + 10 * i + COMPOSITION_BUILDERS.index(builder)),
                          i)
            key = (rec["instruction"], json.dumps(
                [(o["type"], o.get("parameters")) for o in rec["operations"]],
                sort_keys=True))
            if key not in seen:
                seen.add(key)
                candidates.append(rec)
    for builder in OPERATION_BUILDERS:
        for i in range(4):
            rec = builder(_rng(9000 + 10 * i + OPERATION_BUILDERS.index(builder)),
                          i)
            key = (rec["instruction"], json.dumps(
                [(o["type"], o.get("parameters")) for o in rec["operations"]],
                sort_keys=True))
            if key not in seen:
                seen.add(key)
                candidates.append(rec)
    return candidates


def main():
    os.makedirs(OUT, exist_ok=True)
    cands = build_all()
    path = os.path.join(OUT, "_candidates.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for r in cands:
            fh.write(json.dumps(r) + "\n")
    from collections import Counter
    counts = Counter(r["meta"]["test_type"] for r in cands)
    print("candidates:", len(cands), dict(counts))
    print("wrote", path)


if __name__ == "__main__":
    main()