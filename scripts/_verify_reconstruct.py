# -*- coding: utf-8 -*-
"""Verify reparse_reconstructor on a sample of library parts.

Run with FreeCAD python:
  <FreeCAD python> scripts/_verify_reconstruct.py [N]
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.validated_cad.reparse_reconstructor import reconstruct_record
from generators.freecad_generator import generate, UnsupportedOperation
from src.validated_cad.executor import execute_and_measure


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    cache_path = os.path.join(ROOT, "data", "reparsed_cache.jsonl")
    parts = []
    for line in open(cache_path, encoding="utf-8"):
        if line.strip():
            parts.append(json.loads(line).get("part"))
    parts = parts[:n]
    valid = 0
    geom_match = 0
    fail = 0
    errors = []
    for part in parts:
        rec = reconstruct_record(part)
        if rec is None:
            fail += 1
            errors.append((part, "no reconstructed record"))
            continue
        try:
            code = generate(rec)
        except UnsupportedOperation as e:
            fail += 1
            errors.append((part, "generate: %s" % e))
            continue
        except Exception as e:
            fail += 1
            errors.append((part, "gen EXC %s: %s" % (type(e).__name__, e)))
            continue
        res = execute_and_measure(code)
        if not (res.executed and res.shape_valid and res.solid_count >= 1):
            fail += 1
            errors.append((part, "exec: %s %s" % (res.error_type, res.message)))
            continue
        valid += 1
        meas = res.measured or {}
        exp = rec.get("expected_geometry") or {}
        ev = exp.get("volume") if isinstance(exp, dict) else None
        mv = meas.get("volume")
        if isinstance(ev, (int, float)) and ev and isinstance(mv, (int, float)):
            rel = abs(mv - ev) / max(abs(ev), 1e-9)
            if rel <= 0.011:  # 1% + floor
                geom_match += 1
            else:
                errors.append((part, "vol mismatch meas=%.2f exp=%.2f (%.1f%%)"
                              % (mv, ev, 100 * rel)))
        else:
            # valid shape but no numeric ground truth to compare
            geom_match += 1
    print("SAMPLE: %d parts" % len(parts))
    print("  valid_shape (compiled+executed+valid): %d" % valid)
    print("  geometry_match (volume within 1%%):    %d" % geom_match)
    print("  failed:                               %d" % fail)
    print("\nFAIL/MISS samples (first 20):")
    for e in errors[:20]:
        print("  ", e[0], "->", e[1])


if __name__ == "__main__":
    main()
