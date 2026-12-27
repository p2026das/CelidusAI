# -*- coding: utf-8 -*-
"""Re-verify the build123d dataset with the build123d backend (no FreeCAD).

Re-executes every build123d_clean record, compares measured geometry to the
stored ground truth (volume within 1%), and reports pass rate. This proves the
dataset is continuously re-verifiable.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.validated_cad.build123d_backend import execute_and_measure
DATA = os.path.join(ROOT, "data", "build123d_clean")
SPLITS = ("train", "validation", "test")


def main():
    total = 0
    passed = 0
    for split in SPLITS:
        path = os.path.join(DATA, "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            total += 1
            code = rec.get("build123d_code") or ""
            expected = rec.get("expected_geometry") or {}
            res = execute_and_measure(code)
            if not res.ok:
                print("  FAIL %s: %s %s" % (rec["part"], res.error_type,
                                            res.message))
                continue
            ev = expected.get("volume")
            mv = res.measured.get("volume")
            ok = ev is not None and mv is not None and abs(mv - ev) / max(
                abs(ev), 1e-9) <= 0.011
            if ok:
                passed += 1
            else:
                print("  MISMATCH %s: expect vol=%.3f meas vol=%.3f"
                      % (rec["part"], ev, mv))
    print("\nRe-verified build123d dataset: %d / %d pass (%.1f%%)"
          % (passed, total, 100.0 * passed / max(total, 1)))


if __name__ == "__main__":
    main()
