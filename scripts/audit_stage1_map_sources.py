# -*- coding: utf-8 -*-
"""True geometry accuracy audit - stage 1: build the part -> original FCStd
file mapping for freecad_fcstd-origin records.

Ground-truth recovery order (per audit spec):
  1. expanded_v2 expected_geometry (pre-overwrite original record)
  2. source FCStd files (data/reparsed_fcstd sha-keyed downloads + LOCAL_*)

Writes data/audit/part_file_map.json mapping each v3 part name to a local
original FCStd path where one exists.
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE_PATH = os.path.join(ROOT, "fclib_tree.json")
CACHE_DIR = os.path.join(ROOT, "data", "reparsed_fcstd")
V2_DIR = os.path.join(ROOT, "data", "expanded_v2")
OUT_DIR = os.path.join(ROOT, "data", "audit")

LOCAL_EXAMPLES = {
    "ArchDetail": "LOCAL_ArchDetail.FCStd",
    "BIMExample": "LOCAL_BIMExample.FCStd",
    "EngineBlock": "LOCAL_EngineBlock.FCStd",
    "FEMExample": "LOCAL_FEMExample.FCStd",
    "PartDesignExample": "LOCAL_PartDesignExample.FCStd",
    "draft_test_objects": "LOCAL_draft_test_objects.FCStd",
}


def load(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    tree = json.load(open(TREE_PATH, encoding="utf-8"))
    # path -> sha for .FCStd blobs in the FreeCAD library (case-insensitive)
    by_path = {}
    by_base = {}
    for e in tree.get("tree", []):
        p = e.get("path", "")
        if p.lower().endswith(".fcstd"):
            by_path[p.lower()] = e.get("sha", "")
            by_path[p] = e.get("sha", "")
            by_base.setdefault(os.path.basename(p).lower(), []).append(p)

    parts = {}
    for split in ("train", "validation", "test"):
        for r in load(os.path.join(V2_DIR, "%s.jsonl" % split)):
            parts[r["part"]] = r.get("source") or {}

    mapping = {}
    unmatched = []
    for part, src in parts.items():
        kind = src.get("kind", "")
        f = src.get("file") or ""
        entry = {"source_kind": kind, "source_file": f}
        if kind == "freecad_fcstd":
            if not f or "." not in f:
                # bare example name (e.g. 'ArchDetail')
                local = LOCAL_EXAMPLES.get(f)
                if local:
                    entry.update(file=os.path.join(CACHE_DIR, local),
                                 origin="local_example")
                    mapping[part] = entry
                else:
                    unmatched.append(part)
                continue
            norm = f.replace("\\", "/").strip("/")
            sha = by_path.get(norm) or by_path.get(norm.lower())
            if not sha:
                cands = by_base.get(os.path.basename(norm).lower(), [])
                # pick candidate whose path suffix matches best
                fn = norm.lower()
                for c in cands:
                    cn = c.replace("\\", "/").lower()
                    if cn.endswith(fn) or fn.endswith(cn) or \
                            fn.replace(".fcstd", "") == cn.replace(".fcstd", ""):
                        sha = by_path[c]
                        break
            if sha:
                local = os.path.join(CACHE_DIR, sha + ".FCStd")
                entry.update(file=local, origin="freecad_library",
                             lib_path=norm)
                mapping[part] = entry
                if not os.path.exists(local):
                    entry["needs_download"] = True
                continue
        elif kind == "synthetic":
            entry.update(origin="synthetic_parameters")
            mapping[part] = entry
        elif kind == "user_build":
            entry.update(origin="user_build_record")
            mapping[part] = entry
        elif kind == "build123d":
            entry.update(origin="build123d_record")
            mapping[part] = entry
        else:
            unmatched.append(part)

    with open(os.path.join(OUT_DIR, "part_file_map.json"), "w",
              encoding="utf-8") as fh:
        json.dump(mapping, fh, indent=2)

    n_fcstd = sum(1 for m in mapping.values() if m.get("file"))
    print("parts:", len(parts))
    print("with original FCStd file located:", n_fcstd)
    from collections import Counter
    print("origins:", dict(Counter(m.get("origin") for m in mapping.values())))
    print("unmatched freecad_fcstd parts:", len(unmatched))
    for u in unmatched[:15]:
        print("  -", u)


if __name__ == "__main__":
    main()
