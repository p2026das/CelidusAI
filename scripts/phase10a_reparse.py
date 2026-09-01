# -*- coding: utf-8 -*-
"""Phase 10A: download + re-parse source FCStd files to recover real sketch
geometry for expanded_v2 records that lack it.

Only records classified C/D with the dominant blocker "sketch geometry
missing" are targets. The source .FCStd files are downloaded from the FreeCAD
library (raw.githubusercontent.com via curl, matching library_learning.py),
re-parsed with scripts/parsers/freecad_parser.py (which extracts real sketch
geometry + parameters), and the re-parsed record is cached.

Usage:
    python scripts/phase10a_reparse.py [--out data/reparsed_cache.jsonl]
                                       [--limit N]
"""

import json
import os
import subprocess
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

RAW_BASE = "https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/master/"
TREE = os.path.join(ROOT, "fclib_tree.json")
CACHE_DIR = os.path.join(ROOT, "data", "reparsed_fcstd")
DEFAULT_OUT = os.path.join(ROOT, "data", "reparsed_cache.jsonl")

UA = "CelidusAI-Learner/1.0"
LOCAL_EXAMPLES = {
    "ArchDetail": r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\data\examples\ArchDetail.FCStd",
    "BIMExample": r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\data\examples\BIMExample.FCStd",
    "EngineBlock": r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\data\examples\EngineBlock.FCStd",
    "FEMExample": r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\data\examples\FEMExample.FCStd",
    "PartDesignExample": r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\data\examples\PartDesignExample.FCStd",
    "draft_test_objects": r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\data\examples\draft_test_objects.FCStd",
}


def _fetch_curl(url, dest):
    """Download one file via curl. Returns True on success."""
    tmp = dest + ".tmp"
    try:
        proc = subprocess.run(
            ["curl", "-sS", "--max-time", "120", "-A", UA, "-o", tmp, url],
            capture_output=True, timeout=150)
        if proc.returncode != 0:
            return False
        if not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            return False
        os.replace(tmp, dest)
        return True
    except Exception:  # noqa: BLE001
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def _download(path, tree_by_path):
    """Download one library part to the cache dir (sha-keyed). Returns the
    local path or None."""
    entry = tree_by_path.get(path)
    if not entry:
        return None
    sha = entry.get("sha") or ""
    if not sha:
        return None
    os.makedirs(CACHE_DIR, exist_ok=True)
    local = os.path.join(CACHE_DIR, sha + ".FCStd")
    if os.path.exists(local) and os.path.getsize(local) > 0:
        return local
    url = RAW_BASE + urllib.parse.quote(path)
    if _fetch_curl(url, local):
        return local
    return None


def target_parts():
    """Parts in expanded_v2 classified C/D with sketch-geometry blocker."""
    from scripts.phase10a_audit import classify
    out = {}
    for split in ("train", "validation", "test"):
        path = os.path.join(ROOT, "data", "expanded_v2", "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            rec = json.loads(line)
            cls, reason, _ = classify(rec)
            if cls in ("C", "D") and reason.startswith("sketch geometry missing"):
                out[rec.get("part")] = {
                    "split": split, "record": rec,
                    "source_file": (rec.get("source") or {}).get("file", ""),
                }
    return out


def main():
    out_path = DEFAULT_OUT
    limit = None
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--out" and i + 1 < len(args):
            out_path = args[i + 1]
        elif a == "--limit" and i + 1 < len(args):
            limit = int(args[i + 1])

    from scripts.parsers.freecad_parser import parse

    tree = json.load(open(TREE, encoding="utf-8"))
    tree_by_path = {}
    for e in tree.get("tree") or []:
        p = e.get("path") or ""
        if e.get("type") == "blob" and p.lower().endswith(".fcstd"):
            tree_by_path[p] = e

    targets = target_parts()
    print("target records:", len(targets))

    rows = []
    ok = fail = skip = 0
    for idx, (part, info) in enumerate(targets.items()):
        if limit is not None and idx >= limit:
            break
        path = info["source_file"]
        if not path:
            skip += 1
            continue
        local = None
        if path in LOCAL_EXAMPLES:
            local = LOCAL_EXAMPLES[path]
        else:
            local = _download(path, tree_by_path)
        if local is None or not os.path.exists(local):
            fail += 1
            rows.append({"part": part, "status": "download_failed",
                         "source_file": path})
            continue
        try:
            recs = parse(local)
            rec = recs[0]
            rec["part"] = part
            rec["_split"] = info["split"]
            rec["_source_file"] = path
            n_geo = sum(len(s.get("geometry") or []) for s in (rec.get("sketches") or []))
            rec["_geometry_count"] = n_geo
            rows.append(rec)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            fail += 1
            rows.append({"part": part, "status": "parse_failed",
                         "source_file": path, "error": "%s: %s" % (
                             type(exc).__name__, str(exc)[:200])})
        if (idx + 1) % 25 == 0:
            print("  ...%d/%d  ok=%d fail=%d" % (idx + 1, len(targets), ok, fail))

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("reparsed ok=%d download/parse fail=%d skip(no source)=%d -> %s"
          % (ok, fail, skip, out_path))


if __name__ == "__main__":
    main()