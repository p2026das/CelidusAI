# -*- coding: utf-8 -*-
"""Run the self-improving loop over the verified corpus (or a single file) and
demonstrate all four behaviours: capture, enhance (validated), mine, contribute.

Usage:
    python scripts/self_improve.py                 # full verified_combined
    python scripts/self_improve.py --limit 10      # first N records
    python scripts/self_improve.py --file data/build123d_clean/train.jsonl
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from src.validated_cad.self_improvement import SelfImprover


def iter_records(path):
    if not os.path.exists(path):
        return
    for l in open(path, encoding="utf-8"):
        l = l.strip()
        if l:
            yield json.loads(l)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--file", default=None)
    args = ap.parse_args()

    imp = SelfImprover()
    sources = []
    if args.file:
        sources = [args.file]
    else:
        d = os.path.join(ROOT, "data", "verified_combined")
        sources = [os.path.join(d, s) for s in
                   ("train.jsonl", "validation.jsonl", "test.jsonl")]

    captured = 0
    enhanced = 0
    contributed = 0
    for src in sources:
        for rec in iter_records(src):
            instruction = rec.get("instruction") or rec.get("part") or ""
            code = rec.get("build123d_code") or rec.get("freecad_code") or ""
            # base outcome from stored ground truth (these are already verified)
            outcome = {
                "ok": True,
                "status": "pass",
                "measured": rec.get("measured_geometry") or {},
                "failure_types": [],
                "repair_actions": [],
            }
            imp.capture(instruction, rec, outcome, changes=rec.get("changes"))
            captured += 1
            better, report = imp.enhance(instruction, rec)
            if better:
                enhanced += 1
                if imp.contribute(better):
                    contributed += 1
            if args.limit and captured >= args.limit:
                break
        if args.limit and captured >= args.limit:
            break

    tools = imp.mine(min_support=2)

    print("\n=== self-improvement loop complete ===")
    print("captured        : %d interactions" % captured)
    print("enhanced+valid  : %d (re-validated by real execution)" % enhanced)
    print("contributed     : %d designs fed back to training corpus" % contributed)
    print("learned tools   : %d composite tools mined" % len(tools))
    if tools:
        print("   %s" % ", ".join(tools[:8]))
    print("store stats     : %s" % imp.stats())


if __name__ == "__main__":
    main()
