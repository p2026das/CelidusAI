# -*- coding: utf-8 -*-
"""Curated training-dataset generator (Phase 4 + 8).

Generates a small, hand-checkable dataset of text-to-CAD examples, each with:

    instruction      natural-language request
    parameters       named dimensions
    cad_plan         ordered human-readable steps
    cad_ir           intermediate representation (schemas/cad_schema.json)
    freecad_code     deterministic FreeCAD Python (generators/freecad_generator.py)
    expected_geometry bounding box / volume / hole count (analytic, exact)

Design families are chosen to span the agent's tool vocabulary (boxes,
cylinders, spheres, cones, fuses, cuts) and each has *geometric validity
constraints*: holes stay inside plates, inner radii stay below outer radii,
wall thicknesses stay below half the smallest side, etc. Parameter sampling
is deterministic (seeded RNG) so the dataset is reproducible. No values are
invented: expected geometry is computed analytically from the parameters
(box = l*w*h, cylinder = pi*r^2*h, cut = outer - inner, fuse = sum), which is
exact for these non-overlapping primitive compositions.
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

OUT_DIR = os.path.join(ROOT, "data")
SEED = 42


def _rng(seed):
    return random.Random(seed)


def _ri(r, lo, hi):
    return r.randint(lo, hi)


def _rf(r, lo, hi, step=0.5):
    return round(r.uniform(lo, hi) / step) * step


# ---------------------------------------------------------------------------
# Design families. Each takes (rng, idx) and returns one IR record (without
# instruction/plan/code, added later). Expected geometry is analytic.
# ---------------------------------------------------------------------------

def family_mounting_plate(r, idx):
    length = _ri(r, 50, 200)
    width = _ri(r, 30, 120)
    thickness = _ri(r, 3, 20)
    edge = 10
    hole_d = _ri(r, 3, min(20, min(length, width) - 2 * edge - 2))
    hr = hole_d / 2.0
    ops = [
        {"type": "create_box", "name": "base", "parameters":
         {"length": float(length), "width": float(width),
          "height": float(thickness)}, "placement":
         {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    for cx, cy in ((edge, edge), (length - edge, edge),
                   (edge, width - edge), (length - edge, width - edge)):
        ops.append({"type": "create_cylinder", "name": "hole", "parameters":
                    {"radius": hr, "height": float(thickness)}, "placement":
                    {"position": [float(cx), float(cy), 0],
                     "rotation": "unknown"}})
    ops.append({"type": "cut", "name": "plate", "parameters": {},
                "booleans": ["base", "hole", "hole", "hole", "hole"],
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
    vol = (length * width * thickness
           - 4 * math.pi * hr ** 2 * thickness)
    return {
        "part": "mounting_plate_%03d" % idx,
        "parameters": {"length": float(length), "width": float(width),
                       "thickness": float(thickness),
                       "hole_diameter": float(hole_d)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": 0, "ymin": 0, "zmin": 0,
                             "xmax": float(length), "ymax": float(width),
                             "zmax": float(thickness),
                             "length_x": float(length),
                             "length_y": float(width),
                             "length_z": float(thickness)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 4},
        "meta": {"family": "mounting_plate",
                 "instruction_templates": [
                     "Create a {length} x {width} x {thickness} mm mounting "
                     "plate with four {hole_diameter} mm diameter holes near "
                     "the corners.",
                     "Design a rectangular mounting plate {length} mm long, "
                     "{width} mm wide and {thickness} mm thick with four "
                     "{hole_diameter} mm bolt holes, one at each corner.",
                     "Build a base plate {length} mm by {width} mm, "
                     "{thickness} mm thick, with four {hole_diameter} mm "
                     "holes for mounting screws."]},
    }


def family_flange(r, idx):
    radius = _ri(r, 25, 100)
    thickness = _ri(r, 4, 20)
    count = r.choice([4, 4, 6, 6, 8])
    bolt_r = radius - 10
    hole_d = _ri(r, 3, max(3, min(14, int(2 * (bolt_r - 2)))))
    hr = hole_d / 2.0
    ops = [
        {"type": "create_cylinder", "name": "flange", "parameters":
         {"radius": float(radius), "height": float(thickness)},
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    for i in range(count):
        ang = 2 * math.pi * i / count
        ops.append({"type": "create_cylinder", "name": "bolt_hole",
                    "parameters": {"radius": hr, "height": float(thickness)},
                    "placement": {"position": [float(bolt_r * math.cos(ang)),
                                               float(bolt_r * math.sin(ang)),
                                               0], "rotation": "unknown"}})
    ops.append({"type": "cut", "name": "flange", "parameters": {},
                "booleans": ["flange"] + ["bolt_hole"] * count,
                "placement": {"position": [0, 0, 0], "rotation": "unknown"}})
    vol = (math.pi * radius ** 2 * thickness
           - count * math.pi * hr ** 2 * thickness)
    return {
        "part": "flange_%03d" % idx,
        "parameters": {"outer_radius": float(radius),
                       "thickness": float(thickness),
                       "hole_diameter": float(hole_d),
                       "bolt_circle_radius": float(bolt_r),
                       "hole_count": count},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": float(-radius), "ymin": float(-radius),
                             "zmin": 0, "xmax": float(radius),
                             "ymax": float(radius),
                             "zmax": float(thickness),
                             "length_x": float(2 * radius),
                             "length_y": float(2 * radius),
                             "length_z": float(thickness)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": count},
        "meta": {"family": "flange",
                 "instruction_templates": [
                     "Create a round flange {outer_radius} mm radius and "
                     "{thickness} mm thick with {hole_count} evenly spaced "
                     "{hole_diameter} mm holes on a {bolt_circle_radius} mm "
                     "bolt circle.",
                     "Design a circular flange plate with a {bolt_circle_radius} "
                     "mm bolt circle, {hole_count} holes of {hole_diameter} mm "
                     "diameter, outer radius {outer_radius} mm and thickness "
                     "{thickness} mm.",
                     "Build a disk flange, {outer_radius} mm radius, "
                     "{thickness} mm thick, with {hole_count} bolt holes of "
                     "{hole_diameter} mm arranged around the {bolt_circle_radius} "
                     "mm bolt circle."]},
    }


def family_shaft(r, idx):
    radius = _ri(r, 3, 25)
    length = _ri(r, 20, 200)
    ops = [{"type": "create_cylinder", "name": "shaft", "parameters":
            {"radius": float(radius), "height": float(length)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    vol = math.pi * radius ** 2 * length
    return {
        "part": "shaft_%03d" % idx,
        "parameters": {"radius": float(radius), "length": float(length)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": float(-radius), "ymin": float(-radius),
                             "zmin": 0, "xmax": float(radius),
                             "ymax": float(radius), "zmax": float(length),
                             "length_x": float(2 * radius),
                             "length_y": float(2 * radius),
                             "length_z": float(length)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 0},
        "meta": {"family": "shaft",
                 "instruction_templates": [
                     "Create a solid cylindrical shaft {radius} mm radius and "
                     "{length} mm long.",
                     "Design a round shaft with diameter {diameter} mm and "
                     "length {length} mm."]},
    }


def family_pipe(r, idx):
    outer = _ri(r, 10, 50)
    inner = _ri(r, 3, max(3, outer - 2))
    length = _ri(r, 20, 200)
    ops = [
        {"type": "create_cylinder", "name": "outer", "parameters":
         {"radius": float(outer), "height": float(length)},
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
        {"type": "create_cylinder", "name": "inner", "parameters":
         {"radius": float(inner), "height": float(length)},
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
        {"type": "cut", "name": "pipe", "parameters": {},
         "booleans": ["outer", "inner"],
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    vol = math.pi * (outer ** 2 - inner ** 2) * length
    return {
        "part": "pipe_%03d" % idx,
        "parameters": {"outer_radius": float(outer),
                       "inner_radius": float(inner), "length": float(length)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": float(-outer), "ymin": float(-outer),
                             "zmin": 0, "xmax": float(outer),
                             "ymax": float(outer), "zmax": float(length),
                             "length_x": float(2 * outer),
                             "length_y": float(2 * outer),
                             "length_z": float(length)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 1},
        "meta": {"family": "pipe",
                 "instruction_templates": [
                     "Create a hollow pipe with {outer_radius} mm outer radius, "
                     "{inner_radius} mm inner radius and {length} mm length.",
                     "Design a cylindrical tube {length} mm long with a "
                     "{outer_radius} mm outer radius and a {inner_radius} mm "
                     "bore.",
                     "Build a pipe: outer diameter {outer_diameter} mm, inner "
                     "diameter {inner_diameter} mm, {length} mm long."]},
    }


def family_hollow_box(r, idx):
    length = _ri(r, 40, 150)
    width = _ri(r, 40, 150)
    height = _ri(r, 20, 100)
    wall = _ri(r, 2, max(2, min(length, width, height) // 2 - 1))
    ops = [
        {"type": "create_box", "name": "outer", "parameters":
         {"length": float(length), "width": float(width),
          "height": float(height)},
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
        {"type": "create_box", "name": "inner", "parameters":
         {"length": float(length - 2 * wall),
          "width": float(width - 2 * wall),
          "height": float(height - 2 * wall)},
         "placement": {"position": [float(wall), float(wall), float(wall)],
                       "rotation": "unknown"}},
        {"type": "cut", "name": "shell", "parameters": {},
         "booleans": ["outer", "inner"],
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    vol = (length * width * height
           - (length - 2 * wall) * (width - 2 * wall) * (height - 2 * wall))
    return {
        "part": "hollow_box_%03d" % idx,
        "parameters": {"length": float(length), "width": float(width),
                       "height": float(height), "wall_thickness": float(wall)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": 0, "ymin": 0, "zmin": 0,
                             "xmax": float(length), "ymax": float(width),
                             "zmax": float(height),
                             "length_x": float(length),
                             "length_y": float(width),
                             "length_z": float(height)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 0},
        "meta": {"family": "hollow_box",
                 "instruction_templates": [
                     "Create a hollow box {length} x {width} x {height} mm "
                     "with {wall_thickness} mm thick walls.",
                     "Design a rectangular enclosure {length} mm long, "
                     "{width} mm wide and {height} mm tall with "
                     "{wall_thickness} mm wall thickness.",
                     "Build a shell box: {length} x {width} x {height} mm "
                     "outside, {wall_thickness} mm walls."]},
    }


def family_dumbbell(r, idx):
    sphere_r = _ri(r, 8, 25)
    bar_r = _ri(r, 4, 10)
    bar_len = _ri(r, 40, 150)
    # The bar runs along X, PIERCING both weights (like a real dumbbell):
    # bar spans [-L/2, +L/2] where L = bar_len + 2*sphere_r, weights at +/-bar_len/2.
    half = (bar_len + 2 * sphere_r) / 2.0
    ops = [
        {"type": "create_cylinder", "name": "bar", "parameters":
         {"radius": float(bar_r), "height": float(bar_len + 2 * sphere_r)},
         "placement": {"position": [float(-half), 0, 0], "rotation":
                       {"axis": [1, 0, 0], "angle": 90}}},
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
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    # union = 2 spheres + bar - 2 * (sphere-cylinder intersection). The
    # intersection of a sphere with a coaxial cylinder is a spherical lens:
    # V = 4*pi/3 * (R^3 - (R^2 - r^2)^(3/2)).
    v_sphere = (4.0 / 3.0) * math.pi * sphere_r ** 3
    v_bar = math.pi * bar_r ** 2 * (bar_len + 2 * sphere_r)
    radicand = max(0.0, sphere_r ** 2 - bar_r ** 2)
    v_int = (4.0 / 3.0) * math.pi * (sphere_r ** 3 - radicand ** 1.5)
    vol = 2 * v_sphere + v_bar - 2 * v_int
    max_rad = max(bar_r, sphere_r)
    return {
        "part": "dumbbell_%03d" % idx,
        "parameters": {"sphere_radius": float(sphere_r),
                       "bar_radius": float(bar_r),
                       "bar_length": float(bar_len)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": float(-half), "ymin": float(-max_rad),
                             "zmin": float(-max_rad),
                             "xmax": float(half),
                             "ymax": float(max_rad),
                             "zmax": float(max_rad),
                             "length_x": float(2 * half),
                             "length_y": float(2 * max_rad),
                             "length_z": float(2 * max_rad)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 0},
        "meta": {"family": "dumbbell",
                 "instruction_templates": [
                     "Create a dumbbell: two {sphere_radius} mm radius spheres "
                     "connected by a {bar_radius} mm radius, {bar_length} mm "
                     "long cylinder.",
                     "Design a barbell with a {bar_length} mm long handle of "
                     "{bar_radius} mm radius and a {sphere_radius} mm radius "
                     "weight at each end."]},
    }


def family_table(r, idx):
    top_l = _ri(r, 100, 400)
    top_w = _ri(r, 100, 400)
    top_h = _ri(r, 5, 15)
    leg_r = _ri(r, 4, 12)
    leg_h = _ri(r, 50, 150)
    inset = 15
    ops = [
        {"type": "create_cylinder", "name": "leg", "parameters":
         {"radius": float(leg_r), "height": float(leg_h)},
         "placement": {"position": [float(inset), float(inset), 0],
                       "rotation": "unknown"}},
        {"type": "create_cylinder", "name": "leg", "parameters":
         {"radius": float(leg_r), "height": float(leg_h)},
         "placement": {"position": [float(top_l - inset), float(inset), 0],
                       "rotation": "unknown"}},
        {"type": "create_cylinder", "name": "leg", "parameters":
         {"radius": float(leg_r), "height": float(leg_h)},
         "placement": {"position": [float(inset), float(top_w - inset), 0],
                       "rotation": "unknown"}},
        {"type": "create_cylinder", "name": "leg", "parameters":
         {"radius": float(leg_r), "height": float(leg_h)},
         "placement": {"position": [float(top_l - inset),
                                      float(top_w - inset), 0],
                       "rotation": "unknown"}},
        {"type": "create_box", "name": "top", "parameters":
         {"length": float(top_l), "width": float(top_w),
          "height": float(top_h)},
         "placement": {"position": [0, 0, float(leg_h)],
                       "rotation": "unknown"}},
        {"type": "fuse_many", "name": "table", "parameters": {},
         "booleans": ["leg", "leg", "leg", "leg", "top"],
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    # legs occupy z 0..leg_h, top sits on them at z leg_h..leg_h+top_h - no
    # overlap, so the union volume is the exact sum.
    vol = top_l * top_w * top_h + 4 * math.pi * leg_r ** 2 * leg_h
    return {
        "part": "table_%03d" % idx,
        "parameters": {"top_length": float(top_l), "top_width": float(top_w),
                       "top_thickness": float(top_h),
                       "leg_radius": float(leg_r), "leg_height": float(leg_h)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": 0, "ymin": 0, "zmin": 0,
                             "xmax": float(top_l), "ymax": float(top_w),
                             "zmax": float(top_h + leg_h),
                             "length_x": float(top_l),
                             "length_y": float(top_w),
                             "length_z": float(top_h + leg_h)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 0},
        "meta": {"family": "table",
                 "instruction_templates": [
                     "Create a table: a {top_length} x {top_width} x "
                     "{top_thickness} mm top with four cylindrical legs, "
                     "{leg_radius} mm radius and {leg_height} mm tall, one at "
                     "each corner.",
                     "Design a simple table with a {top_length} by {top_width} "
                     "mm top, {top_thickness} mm thick, supported by four "
                     "{leg_radius} mm radius legs {leg_height} mm long.",
                     "Build a desk with a {top_length} x {top_width} x "
                     "{top_thickness} mm top and four {leg_radius} mm radius "
                     "legs of {leg_height} mm."]},
    }


def family_bracket(r, idx):
    base_l = _ri(r, 40, 150)
    base_w = _ri(r, 20, 60)
    thickness = _ri(r, 5, 15)
    arm_h = _ri(r, 40, 150)
    hole_d = _ri(r, 4, min(10, min(base_w, thickness) - 1))
    hr = hole_d / 2.0
    ops = [
        {"type": "create_box", "name": "base", "parameters":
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
         "placement": {"position": [float(base_l / 2), float(base_w / 2), 0],
                       "rotation": "unknown"}},
        {"type": "fuse_many", "name": "bracket_body", "parameters": {},
         "booleans": ["base", "arm"],
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
        {"type": "cut", "name": "bracket", "parameters": {},
         "booleans": ["bracket_body", "hole"],
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    # base and arm overlap in the corner region (thickness x width x
    # thickness); the hole only cuts the base's thickness.
    overlap = thickness * base_w * thickness
    vol = (base_l * base_w * thickness + thickness * base_w * arm_h
           - overlap - math.pi * hr ** 2 * thickness)
    return {
        "part": "bracket_%03d" % idx,
        "parameters": {"base_length": float(base_l), "base_width": float(base_w),
                       "thickness": float(thickness), "arm_height": float(arm_h),
                       "hole_diameter": float(hole_d)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": 0, "ymin": 0, "zmin": 0,
                             "xmax": float(base_l),
                             "ymax": float(base_w),
                             "zmax": float(max(thickness, arm_h)),
                             "length_x": float(base_l),
                             "length_y": float(base_w),
                             "length_z": float(max(thickness, arm_h))},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 1},
        "meta": {"family": "bracket",
                 "instruction_templates": [
                     "Create an L-shaped bracket: a {base_length} x "
                     "{base_width} mm base, {thickness} mm thick, with a "
                     "{thickness} mm thick vertical arm {arm_height} mm tall, "
                     "and a {hole_diameter} mm hole through the base.",
                     "Design a corner bracket with a {base_length} mm long "
                     "base flange, {base_width} mm wide, {thickness} mm thick, "
                     "an {arm_height} mm vertical plate and one {hole_diameter} "
                     "mm mounting hole.",
                     "Build an angle bracket with a {base_length} x "
                     "{base_width} mm base, an {arm_height} mm arm, "
                     "{thickness} mm stock thickness and a {hole_diameter} "
                     "mm hole in the base."]},
    }


def family_cone(r, idx):
    r1 = _ri(r, 10, 40)
    r2 = _ri(r, 1, max(1, r1 - 5))
    height = _ri(r, 10, 60)
    ops = [{"type": "create_cone", "name": "cone", "parameters":
            {"radius1": float(r1), "radius2": float(r2),
             "height": float(height)},
            "placement": {"position": [0, 0, 0], "rotation": "unknown"}}]
    vol = math.pi * height / 3.0 * (r1 ** 2 + r1 * r2 + r2 ** 2)
    return {
        "part": "cone_%03d" % idx,
        "parameters": {"radius1": float(r1), "radius2": float(r2),
                       "height": float(height)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": float(-r1), "ymin": float(-r1), "zmin": 0,
                             "xmax": float(r1), "ymax": float(r1),
                             "zmax": float(height),
                             "length_x": float(2 * r1),
                             "length_y": float(2 * r1),
                             "length_z": float(height)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 0},
        "meta": {"family": "cone",
                 "instruction_templates": [
                     "Create a cone with bottom radius {radius1} mm, top radius "
                     "{radius2} mm and height {height} mm.",
                     "Design a conical funnel part with a {radius1} mm base "
                     "radius, {radius2} mm top radius and {height} mm height.",
                     "Build a frustum cone: radius {radius1} mm at the bottom, "
                     "{radius2} mm at the top, {height} mm tall."]},
    }


def family_washer(r, idx):
    outer = _ri(r, 10, 40)
    inner = _ri(r, 3, max(3, outer - 2))
    thickness = _ri(r, 2, 8)
    ops = [
        {"type": "create_cylinder", "name": "outer", "parameters":
         {"radius": float(outer), "height": float(thickness)},
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
        {"type": "create_cylinder", "name": "inner", "parameters":
         {"radius": float(inner), "height": float(thickness)},
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
        {"type": "cut", "name": "washer", "parameters": {},
         "booleans": ["outer", "inner"],
         "placement": {"position": [0, 0, 0], "rotation": "unknown"}},
    ]
    vol = math.pi * (outer ** 2 - inner ** 2) * thickness
    return {
        "part": "washer_%03d" % idx,
        "parameters": {"outer_radius": float(outer),
                       "inner_radius": float(inner),
                       "thickness": float(thickness)},
        "operations": ops,
        "expected_geometry": {
            "bounding_box": {"xmin": float(-outer), "ymin": float(-outer),
                             "zmin": 0, "xmax": float(outer),
                             "ymax": float(outer), "zmax": float(thickness),
                             "length_x": float(2 * outer),
                             "length_y": float(2 * outer),
                             "length_z": float(thickness)},
            "volume": vol, "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(ops), "hole_count": 1},
        "meta": {"family": "washer",
                 "instruction_templates": [
                     "Create a flat washer with {outer_radius} mm outer radius, "
                     "{inner_radius} mm inner radius and {thickness} mm thick.",
                     "Design a circular washer, {outer_diameter} mm outside "
                     "diameter, {inner_diameter} mm hole, {thickness} mm "
                     "thick.",
                     "Build a washer disc with a {outer_radius} mm outer "
                     "radius, {inner_radius} mm bore and {thickness} mm "
                     "thickness."]},
    }


FAMILIES = [
    family_mounting_plate,
    family_flange,
    family_shaft,
    family_pipe,
    family_hollow_box,
    family_dumbbell,
    family_table,
    family_bracket,
    family_cone,
    family_washer,
]

FAMILY_NAMES = {f.__name__.replace("family_", ""): f for f in FAMILIES}


def _fmt(params):
    """Format params for instruction templates: map alternate names."""
    out = {}
    for k, v in params.items():
        out[k] = v
    # alternate spellings used by templates
    if "hole_diameter" in out:
        out["diameter"] = out["hole_diameter"]
        out["hole_d"] = out["hole_diameter"]
    if "outer_radius" in out:
        out["outer_diameter"] = 2 * out["outer_radius"]
        out["radius"] = out["outer_radius"]
    if "inner_radius" in out:
        out["inner_diameter"] = 2 * out["inner_radius"]
    if "radius" in out and "outer_radius" not in out:
        out["diameter"] = 2 * out["radius"]
    if "sphere_radius" in out:
        out["radius"] = out["sphere_radius"]
    return out


def build_example(family_fn, rng, idx):
    """One complete training example for a family + variation index."""
    rec = family_fn(rng, idx)
    params = _fmt(rec["parameters"])
    tpls = rec["meta"]["instruction_templates"]
    instruction = rng.choice(tpls).format(**params)
    # human plan steps derived from the operations
    plan = _plan_for(rec)
    rec["instruction"] = instruction
    rec["cad_plan"] = plan
    rec["freecad_code"] = generate(rec)
    rec["source"] = {
        "kind": "synthetic",
        "file": "",
        "category": rec["meta"]["family"],
        "keywords": [rec["meta"]["family"], "synthetic"],
        "content_hash": "",
    }
    rec.pop("meta", None)
    return rec


def _plan_for(rec):
    """Ordered human-readable plan steps from the IR operations."""
    plan = []
    for op in rec["operations"]:
        t = op["type"]
        p = op["parameters"]
        name = op.get("name", t)
        if t == "create_box":
            plan.append("Create a rectangular block %g x %g x %g mm." % (
                p["length"], p["width"], p["height"]))
        elif t == "create_cylinder":
            plan.append("Create a cylinder of radius %g mm and height %g mm." % (
                p["radius"], p["height"]))
        elif t == "create_sphere":
            plan.append("Create a sphere of radius %g mm." % p["radius"])
        elif t == "create_cone":
            plan.append("Create a cone with radii %g/%g mm and height %g mm." % (
                p["radius1"], p["radius2"], p["height"]))
        elif t in ("fuse", "fuse_many"):
            plan.append("Fuse the solids together into %s." % name)
        elif t == "cut":
            plan.append("Cut the subtractive solids from the base (%s)." % name)
        else:
            plan.append("Apply %s." % t)
    return plan


def generate_dataset(per_family=10, seed=SEED, out_dir=OUT_DIR, splits=None):
    """Generate the full dataset and write train/validation/test JSONL.

    Splits are deterministic and family-balanced: for each family the
    variations are partitioned 70/15/15.
    """
    splits = splits or {"train": 0.7, "validation": 0.15, "test": 0.15}
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "raw"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "processed"), exist_ok=True)

    examples = []
    for family_fn in FAMILIES:
        rng = _rng(seed + FAMILIES.index(family_fn) * 1000)
        for i in range(per_family):
            examples.append(build_example(family_fn, rng, i))

    buckets = {"train": [], "validation": [], "test": []}
    for family_idx, family_fn in enumerate(FAMILIES):
        fam_examples = [e for e in examples
                        if e["source"]["category"]
                        == family_fn.__name__.replace("family_", "")]
        n = len(fam_examples)
        n_train = int(round(n * splits["train"]))
        n_val = int(round(n * splits["validation"]))
        for j, e in enumerate(fam_examples):
            if j < n_train:
                buckets["train"].append(e)
            elif j < n_train + n_val:
                buckets["validation"].append(e)
            else:
                buckets["test"].append(e)

    paths = {}
    for split, recs in buckets.items():
        path = os.path.join(out_dir, "%s.jsonl" % split)
        with open(path, "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
        paths[split] = path
    return buckets, paths


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--per-family", type=int, default=10,
                    help="examples per design family (default 10 -> 100 total)")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", default=OUT_DIR)
    args = ap.parse_args(argv)
    buckets, paths = generate_dataset(per_family=args.per_family,
                                      seed=args.seed, out_dir=args.out)
    for split, path in paths.items():
        print("%-10s %3d examples -> %s" % (split, len(buckets[split]), path))
    total = sum(len(v) for v in buckets.values())
    print("total: %d examples" % total)


if __name__ == "__main__":
    main()
