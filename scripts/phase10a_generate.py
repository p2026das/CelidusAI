# -*- coding: utf-8 -*-
"""Phase 10A: merge re-parsed records into expanded_v2 records and generate
FreeCAD Python for every record that compiles.

Merging is deterministic and never invents values:
  - operations/sketches come from the re-parsed source file (real geometry),
  - op-level record parameters (lengths/radii) come from the re-parse,
  - record-level parameters keep both sources (op values win).

Writes one JSONL per generated record: the merged record plus the emitted
``code`` and ``compile_ok`` flag.

Usage:
    python scripts/phase10a_generate.py [--out data/phase10a_merged.jsonl]
"""

import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_OUT = os.path.join(ROOT, "data", "phase10a_merged.jsonl")
CACHE = os.path.join(ROOT, "data", "reparsed_cache.jsonl")

from generators.freecad_generator import generate, UnsupportedOperation  # noqa: E402


def load_cache():
    cache = {}
    for line in open(CACHE, encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        cache[r["part"]] = r
    return cache


def merge_record(rec, rp):
    """Merge a re-parsed record into an expanded_v2 record (returns a deep
    copy; the source records are never mutated)."""
    merged = copy.deepcopy(rec)
    merged["operations"] = rp["operations"]
    merged["sketches"] = rp["sketches"]
    params = dict(rec.get("parameters") or {})
    if rp.get("parameters"):
        params.update(rp["parameters"])
    merged["parameters"] = params
    merged["_reparse"] = {
        "source_file": rp.get("_source_file"),
        "geometry_count": rp.get("_geometry_count"),
        "sketch_count": len(rp.get("sketches") or []),
    }
    return merged


def main():
    out_path = DEFAULT_OUT
    if len(sys.argv) > 1 and sys.argv[1] == "--out":
        out_path = sys.argv[2]
    cache = load_cache()
    rows = []
    ok = total = 0
    by_split = {}
    for split in ("train", "validation", "test"):
        path = os.path.join(ROOT, "data", "expanded_v2", "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            rec = json.loads(line)
            rp = cache.get(rec.get("part"))
            if not rp:
                continue
            total += 1
            merged = merge_record(rec, rp)
            merged["_split"] = split
            try:
                code = generate(merged)
                merged["code"] = code
                merged["compile_ok"] = True
                ok += 1
            except UnsupportedOperation as exc:
                merged["compile_ok"] = False
                merged["compile_error"] = "%s" % exc
            except Exception as exc:  # noqa: BLE001
                merged["compile_ok"] = False
                merged["compile_error"] = "%s: %s" % (
                    type(exc).__name__, exc)
            rows.append(merged)
            by_split[split] = by_split.get(split, 0) + 1
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("merged/generated %d re-parsed records; compiled=%d (%d%%)"
          % (total, ok, round(100.0 * ok / total)))
    for s, n in by_split.items():
        print("  %s: %d" % (s, n))


if __name__ == "__main__":
    main()