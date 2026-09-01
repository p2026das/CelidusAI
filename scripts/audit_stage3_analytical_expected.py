# -*- coding: utf-8 -*-
"""Audit stage 3: derive EXPECTED geometry from ORIGINAL parameters +
operation sequences (independent builder).

This is the "original parameter-based / analytical geometry" path required by
the audit spec (section 6). It builds the intended model DIRECTLY from the
record's original `operations` array using its own interpreter - never from
generated freecad_code and never from measured_geometry.

Supported ops (complete-parameter only; nothing is invented):
  create_box, create_cylinder, create_sphere, create_cone,
  fuse, fuse_many, cut, common, common_many

If any operation is unsupported or lacks required dimensions the record is
marked unsupported_ops -> ground truth stays UNKNOWN for it.

Run under FreeCAD python:
  <freecad>/bin/python.exe scripts/audit_stage3_analytical_expected.py

Output: data/audit/analytical_expected_geometry.jsonl
"""
import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from src.validated_cad.executor import detect_features, detect_holes  # noqa

V2_DIR = os.path.join(ROOT, "data", "expanded_v2")
MAP_PATH = os.path.join(ROOT, "data", "audit", "part_file_map.json")
OUT_PATH = os.path.join(ROOT, "data", "audit",
                        "analytical_expected_geometry.jsonl")

PRIMITIVES = {"create_box", "create_cylinder", "create_sphere",
              "create_cone"}


def _num(p, key):
    v = p.get(key)
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def _pos(op):
    pl = op.get("placement") or {}
    pos = pl.get("position") if isinstance(pl, dict) else None
    if isinstance(pos, (list, tuple)) and len(pos) == 3 and \
            all(isinstance(v, (int, float)) for v in pos):
        return App.Vector(*[float(v) for v in pos])
    return App.Vector(0, 0, 0)


def _axis(op):
    pl = op.get("placement") or {}
    rot = pl.get("rotation") if isinstance(pl, dict) else None
    if isinstance(rot, dict):
        ax = rot.get("axis")
        if isinstance(ax, (list, tuple)) and len(ax) == 3 and \
                all(isinstance(v, (int, float)) for v in ax) and \
                any(v != 0 for v in ax):
            v = App.Vector(*[float(x) for x in ax])
            return v.normalize()
    return App.Vector(0, 0, 1)


def build_primitive(op):
    t = op["type"]
    p = op.get("parameters") or {}
    if t == "create_box":
        L = _num(p, "length"); W = _num(p, "width"); H = _num(p, "height")
        if None in (L, W, H):
            return None
        return Part.makeBox(L, W, H, _pos(op))
    if t == "create_cylinder":
        r = _num(p, "radius"); h = _num(p, "height")
        if r is None:
            d = _num(p, "diameter")
            r = d / 2.0 if d else None
        if r is None or h is None:
            return None
        return Part.makeCylinder(r, h, _pos(op), _axis(op))
    if t == "create_sphere":
        r = _num(p, "radius")
        if r is None:
            d = _num(p, "diameter")
            r = d / 2.0 if d else None
        if r is None:
            return None
        return Part.makeSphere(r, _pos(op))
    if t == "create_cone":
        r1 = _num(p, "radius1"); r2 = _num(p, "radius2")
        h = _num(p, "height")
        if r1 is None or h is None:
            return None
        r2 = r2 if r2 is not None else 0.0
        return Part.makeCone(r1, r2, h, _pos(op), _axis(op))
    return None


def measure(shape):
    solids = list(shape.Solids) if shape.Solids else [shape]
    if not solids:
        return None
    vol = sum(s.Volume for s in solids)
    area = sum(s.Area for s in solids)
    bb = shape.BoundBox
    tvol = vol if vol > 0 else 1.0
    com = [sum(s.CenterOfMass.x * max(s.Volume, 0.0) for s in solids) / tvol,
           sum(s.CenterOfMass.y * max(s.Volume, 0.0) for s in solids) / tvol,
           sum(s.CenterOfMass.z * max(s.Volume, 0.0) for s in solids) / tvol]
    feats = detect_features(shape)
    holes = detect_holes(shape)
    return {
        "volume": vol,
        "surface_area": area,
        "bounding_box": {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength},
        "center_of_mass": com,
        "solid_count": len(solids),
        "holes": holes,
        "fillet_radii": feats["fillet_radii"],
        "chamfer_sizes": feats["chamfer_sizes"],
    }


def evaluate(ops):
    """Interpret an operation sequence independently.
    Returns (final_shape, error)."""
    env = {}          # name -> shape
    order = []        # creation order of solid-producing op names
    final = None
    for i, op in enumerate(ops):
        t = op.get("type")
        name = op.get("name") or "op_%d" % i
        if t in PRIMITIVES:
            sh = build_primitive(op)
            if sh is None:
                return None, "incomplete_parameters:%s" % t
            env[name] = sh
            order.append(name)
            final = sh
        elif t in ("fuse", "fuse_many"):
            refs = op.get("booleans") or []
            shapes = [env[r] for r in refs if r in env] or \
                     [env[n] for n in order]
            if len(shapes) < 2:
                return None, "boolean_needs_2_operands:%s" % t
            acc = shapes[0]
            for s in shapes[1:]:
                try:
                    acc = acc.fuse(s)
                except Exception:  # noqa: BLE001
                    return None, "fuse_failed"
            env[name] = acc
            order.append(name)
            final = acc
        elif t == "cut":
            refs = op.get("booleans") or []
            shapes = [env[r] for r in refs if r in env]
            if len(shapes) < 2:
                return None, "cut_needs_base_and_tool"
            base = shapes[0]
            try:
                tools = shapes[1]
                if len(shapes) > 2:
                    tools = shapes[1].multiFuse(shapes[2:])
                res = base.cut(tools)
            except Exception:  # noqa: BLE001
                return None, "cut_failed"
            env[name] = res
            order.append(name)
            final = res
        elif t == "common_many":
            refs = op.get("booleans") or []
            shapes = [env[r] for r in refs if r in env] or \
                     [env[n] for n in order]
            if len(shapes) < 2:
                return None, "common_needs_2_operands"
            acc = shapes[0]
            for s in shapes[1:]:
                try:
                    acc = acc.common(s)
                except Exception:  # noqa: BLE001
                    return None, "common_failed"
            env[name] = acc
            order.append(name)
            final = acc
        else:
            return None, "unsupported_op:%s" % t
    if final is None:
        return None, "no_operations"
    return final, None


def main():
    mapping = json.load(open(MAP_PATH, encoding="utf-8"))
    targets = {p for p, m in mapping.items()
               if m.get("origin") in ("synthetic_parameters",
                                      "user_build_record",
                                      "build123d_record")}
    done = set()
    if os.path.exists(OUT_PATH):
        for line in open(OUT_PATH, encoding="utf-8"):
            if line.strip():
                try:
                    done.add(json.loads(line)["part"])
                except Exception:  # noqa: BLE001
                    pass

    fh = open(OUT_PATH, "a", encoding="utf-8")
    stats = {}
    n = 0
    t0 = time.time()
    for split in ("train", "validation", "test"):
        p = os.path.join(V2_DIR, "%s.jsonl" % split)
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            part = r["part"]
            if part not in targets or part in done:
                continue
            n += 1
            out = {"part": part}
            try:
                shape, err = evaluate(r.get("operations") or [])
                if shape is None:
                    out["status"] = "unsupported_ops"
                    out["reason"] = err
                else:
                    geo = measure(shape)
                    if geo is None:
                        out["status"] = "empty_result"
                    else:
                        out["status"] = "derived"
                        out["expected_geometry"] = geo
            except Exception as exc:  # noqa: BLE001
                out["status"] = "error"
                out["reason"] = "%s: %s" % (type(exc).__name__,
                                            str(exc)[:200])
            stats[out["status"]] = stats.get(out["status"], 0) + 1
            fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            fh.flush()
    fh.close()
    print("DONE %s in %.1fs" % (stats, time.time() - t0))


if __name__ == "__main__":
    main()
